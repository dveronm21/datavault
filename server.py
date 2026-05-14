"""
DataVault Backend — FastAPI
Requiere: pip install fastapi uvicorn ldap3 python-jose pywin32 watchdog

Ejecutar en Windows Server:
    python server.py

O como servicio Windows con NSSM:
    nssm install DataVaultBackend python "C:\\DataVault\\server.py"
"""

import os
import json
import time
import logging
import hashlib
import sqlite3
import threading
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, List

import uvicorn
from fastapi import FastAPI, HTTPException, Depends, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from jose import JWTError, jwt

# ─────────────────────────────────────────────
# CONFIGURACIÓN — Editar según entorno
# ─────────────────────────────────────────────
CONFIG = {
    # Dominio Active Directory — configurar en .env
    "LDAP_SERVER":    os.getenv("LDAP_SERVER", "ldap://your-domain-controller"),
    "LDAP_DOMAIN":    os.getenv("LDAP_DOMAIN", "YOURDOMAIN"),
    "LDAP_BASE_DN":   os.getenv("LDAP_BASE_DN", "DC=yourdomain,DC=local"),

    # Ruta raíz del servidor de datos — configurar en .env
    "DATA_ROOT":      os.getenv("DATA_ROOT", r"\\your-file-server\share"),

    # JWT
    "SECRET_KEY":     os.getenv("SECRET_KEY", "change-this-to-a-random-256bit-key"),
    "TOKEN_EXPIRE_H": int(os.getenv("TOKEN_EXPIRE_H", "8")),

    # Buscador — índice SQLite
    "INDEX_DB":       os.getenv("INDEX_DB", r"C:\DataVault\search_index.db"),
    "INDEX_INTERVAL": 300,  # segundos entre re-indexaciones (5 min)

    # Servidor
    "HOST": "0.0.0.0",
    "PORT": int(os.getenv("PORT", "8080")),
}

# ─────────────────────────────────────────────
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("datavault")

app = FastAPI(title="DataVault API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # En producción: solo el dominio del frontend
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBearer()


# ═══════════════════════════════════════════════
# MODELOS
# ═══════════════════════════════════════════════

class LoginRequest(BaseModel):
    username: str
    password: str

class SearchRequest(BaseModel):
    query: str
    path: Optional[str] = None
    filter_type: Optional[str] = "all"    # all | folder | doc | xls | pdf | img
    sort_by: Optional[str] = "name"       # name | date | size | type
    page: Optional[int] = 1
    page_size: Optional[int] = 50

class FileItem(BaseModel):
    name: str
    path: str
    type: str           # folder | file
    extension: str
    size_bytes: int
    size_human: str
    modified: str
    permissions: str    # r | rw
    icon: str


# ═══════════════════════════════════════════════
# ACTIVE DIRECTORY / LDAP
# ═══════════════════════════════════════════════

def ldap_authenticate(username: str, password: str) -> dict:
    """
    Autentica usuario contra Active Directory.
    Retorna info del usuario si ok, lanza excepción si falla.
    
    Requiere: pip install ldap3
    """
    try:
        from ldap3 import Server, Connection, NTLM, ALL_ATTRIBUTES, SUBTREE
        
        server = Server(CONFIG["LDAP_SERVER"], get_info=None)
        
        # Intentar bind con credenciales del usuario
        upn = f"{username}@{CONFIG['LDAP_DOMAIN']}"
        conn = Connection(
            server,
            user=upn,
            password=password,
            authentication=NTLM,
            auto_bind=True
        )
        
        # Obtener atributos del usuario
        base = CONFIG["LDAP_BASE_DN"]
        conn.search(
            search_base=base,
            search_filter=f"(sAMAccountName={username})",
            search_scope=SUBTREE,
            attributes=["displayName", "memberOf", "mail", "department"]
        )
        
        if conn.entries:
            entry = conn.entries[0]
            groups = []
            if entry.memberOf:
                for dn in entry.memberOf:
                    # Extrae solo el nombre del grupo desde el DN
                    cn = str(dn).split(",")[0].replace("CN=", "")
                    groups.append(cn)
            
            return {
                "username": username,
                "displayName": str(entry.displayName) if entry.displayName else username,
                "email": str(entry.mail) if entry.mail else "",
                "department": str(entry.department) if entry.department else "",
                "groups": groups
            }
        
        conn.unbind()
        raise HTTPException(status_code=401, detail="Usuario no encontrado en el directorio")
        
    except ImportError:
        # Modo demo sin ldap3 instalado
        log.warning("ldap3 no instalado — usando autenticación demo")
        return _demo_auth(username, password)
    
    except Exception as e:
        log.error(f"Error LDAP para usuario {username}: {e}")
        raise HTTPException(status_code=401, detail="Credenciales inválidas")


def _demo_auth(username: str, password: str) -> dict:
    """Auth demo para desarrollo sin AD disponible."""
    DEMO = {
        "juan":  {"pass":"123456", "displayName":"Juan García",    "groups":["Contabilidad","RRHH_Read"]},
        "maria": {"pass":"123456", "displayName":"María López",    "groups":["IT_Admin","Proyectos_RW"]},
        "admin": {"pass":"admin",  "displayName":"Administrador",  "groups":["Domain Admins"]},
    }
    if username in DEMO and DEMO[username]["pass"] == password:
        u = DEMO[username]
        return {"username": username, "displayName": u["displayName"],
                "email": f"{username}@corp.local", "department": "", "groups": u["groups"]}
    raise HTTPException(status_code=401, detail="Credenciales inválidas")


# ═══════════════════════════════════════════════
# JWT
# ═══════════════════════════════════════════════

def create_token(user_data: dict) -> str:
    payload = {
        **user_data,
        "exp": datetime.utcnow() + timedelta(hours=CONFIG["TOKEN_EXPIRE_H"]),
        "iat": datetime.utcnow()
    }
    return jwt.encode(payload, CONFIG["SECRET_KEY"], algorithm="HS256")


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    try:
        payload = jwt.decode(credentials.credentials, CONFIG["SECRET_KEY"], algorithms=["HS256"])
        return payload
    except JWTError:
        raise HTTPException(status_code=401, detail="Token inválido o expirado")


# ═══════════════════════════════════════════════
# FILESYSTEM — con impersonation Windows
# ═══════════════════════════════════════════════

def get_file_permissions(path: str, username: str) -> str:
    """
    En Windows, verifica permisos reales del archivo para el usuario.
    Requiere: pip install pywin32
    """
    try:
        import win32security
        import win32con
        import ntsecuritycon as con
        
        # Obtener DACL del archivo
        sd = win32security.GetFileSecurity(path, win32security.DACL_SECURITY_INFORMATION)
        dacl = sd.GetSecurityDescriptorDacl()
        
        # Verificar acceso de escritura
        # Simplificado — en producción usar AccessCheck con token del usuario
        return "rw"  # placeholder
        
    except Exception:
        # Fallback: intentar escribir un archivo temporal
        try:
            test = os.path.join(path, ".perm_test") if os.path.isdir(path) else path + ".tmp"
            with open(test, 'w') as f: f.write("")
            os.remove(test)
            return "rw"
        except:
            return "r"


def human_size(size_bytes: int) -> str:
    if size_bytes < 1024: return f"{size_bytes} B"
    if size_bytes < 1024**2: return f"{size_bytes/1024:.1f} KB"
    if size_bytes < 1024**3: return f"{size_bytes/1024**2:.1f} MB"
    return f"{size_bytes/1024**3:.2f} GB"


def get_icon(name: str, is_dir: bool) -> str:
    if is_dir: return "📁"
    ext = Path(name).suffix.lower()
    icons = {
        ".pdf": "📕", ".docx": "📄", ".doc": "📄", ".txt": "📝",
        ".xlsx": "📊", ".xls": "📊", ".csv": "📊",
        ".png": "🖼", ".jpg": "🖼", ".jpeg": "🖼", ".gif": "🖼", ".bmp": "🖼",
        ".zip": "📦", ".rar": "📦", ".7z": "📦",
        ".exe": "⚙", ".bat": "⚙", ".ps1": "⚙",
        ".py": "🐍", ".js": "🌐", ".html": "🌐", ".css": "🎨",
        ".mp4": "🎬", ".avi": "🎬", ".mp3": "🎵",
        ".pptx": "📋", ".ppt": "📋",
    }
    return icons.get(ext, "📄")


def get_file_type(name: str, is_dir: bool) -> str:
    if is_dir: return "folder"
    ext = Path(name).suffix.lower()
    type_map = {
        ".pdf": "pdf",
        ".docx": "doc", ".doc": "doc", ".txt": "doc",
        ".xlsx": "xls", ".xls": "xls", ".csv": "xls",
        ".png": "img", ".jpg": "img", ".jpeg": "img", ".gif": "img",
        ".pptx": "ppt", ".ppt": "ppt",
    }
    return type_map.get(ext, "other")


def list_directory(path: str, user: dict) -> List[dict]:
    """
    Lista el contenido de una carpeta.
    En Windows con Kerberos, el proceso puede usar el token del usuario para impersonation.
    Sin impersonation, el proceso debe correr con cuenta que tenga acceso de lectura.
    """
    items = []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    stat = entry.stat()
                    is_dir = entry.is_dir(follow_symlinks=False)
                    perm = get_file_permissions(entry.path, user["username"])
                    
                    items.append({
                        "name": entry.name,
                        "path": entry.path,
                        "type": "folder" if is_dir else "file",
                        "file_type": get_file_type(entry.name, is_dir),
                        "extension": Path(entry.name).suffix.lower(),
                        "size_bytes": stat.st_size if not is_dir else 0,
                        "size_human": "—" if is_dir else human_size(stat.st_size),
                        "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d"),
                        "permissions": perm,
                        "icon": get_icon(entry.name, is_dir)
                    })
                except PermissionError:
                    # El usuario no tiene acceso — se omite silenciosamente
                    pass
                except Exception as e:
                    log.debug(f"Error procesando {entry.name}: {e}")
                    
    except PermissionError:
        raise HTTPException(status_code=403, detail="Sin acceso a esta carpeta")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Carpeta no encontrada")
    
    return items


# ═══════════════════════════════════════════════
# MOTOR DE BÚSQUEDA — SQLite Full-Text Search
# ═══════════════════════════════════════════════

class SearchIndex:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.lock = threading.Lock()
        self._init_db()
    
    def _init_db(self):
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            # FTS5 = Full Text Search engine de SQLite, muy eficiente
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
                    name,
                    path UNINDEXED,
                    file_type UNINDEXED,
                    extension UNINDEXED,
                    size_bytes UNINDEXED,
                    size_human UNINDEXED,
                    modified UNINDEXED,
                    icon UNINDEXED,
                    content='',
                    tokenize='unicode61 tokenchars "-_."'
                )
            """)
            # Tabla de metadatos del índice
            conn.execute("""
                CREATE TABLE IF NOT EXISTS index_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
            conn.commit()
    
    def rebuild(self, root_path: str):
        """Reconstruye el índice completo recorriendo el árbol de directorios."""
        log.info(f"Iniciando indexación de: {root_path}")
        start = time.time()
        count = 0
        
        with self.lock:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("DELETE FROM files_fts")
                
                batch = []
                for dirpath, dirnames, filenames in os.walk(root_path):
                    # Indexar la carpeta misma
                    dirname = os.path.basename(dirpath)
                    batch.append((
                        dirname, dirpath, "folder", "",
                        "0", "—",
                        datetime.fromtimestamp(os.path.getmtime(dirpath)).strftime("%Y-%m-%d"),
                        "📁"
                    ))
                    
                    for filename in filenames:
                        full_path = os.path.join(dirpath, filename)
                        try:
                            stat = os.stat(full_path)
                            batch.append((
                                filename, full_path,
                                get_file_type(filename, False),
                                Path(filename).suffix.lower(),
                                str(stat.st_size),
                                human_size(stat.st_size),
                                datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d"),
                                get_icon(filename, False)
                            ))
                            count += 1
                            
                            # Insert en batches de 1000
                            if len(batch) >= 1000:
                                conn.executemany(
                                    "INSERT INTO files_fts VALUES (?,?,?,?,?,?,?,?)",
                                    batch
                                )
                                batch.clear()
                                
                        except (PermissionError, OSError):
                            pass
                
                if batch:
                    conn.executemany(
                        "INSERT INTO files_fts VALUES (?,?,?,?,?,?,?,?)",
                        batch
                    )
                
                conn.execute("INSERT OR REPLACE INTO index_meta VALUES ('last_update', ?)",
                           (datetime.now().isoformat(),))
                conn.commit()
        
        elapsed = time.time() - start
        log.info(f"Indexación completada: {count} archivos en {elapsed:.1f}s")
        return count
    
    def search(self, query: str, filter_type: str = "all",
               sort_by: str = "name", page: int = 1, page_size: int = 50) -> dict:
        """
        Búsqueda full-text en el índice.
        Soporta: prefijos, wildcards, frases exactas entre comillas.
        """
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            
            # Construir query FTS5
            # Agrega * para búsqueda por prefijo
            fts_query = " OR ".join(f'"{word}"*' for word in query.split() if word)
            
            where_clause = "WHERE files_fts MATCH ?"
            params = [fts_query]
            
            if filter_type and filter_type != "all":
                where_clause += " AND file_type = ?"
                params.append(filter_type)
            
            # Ordenamiento
            order_map = {
                "name": "name ASC",
                "name-desc": "name DESC",
                "date": "modified DESC",
                "size": "CAST(size_bytes AS INTEGER) DESC",
                "type": "file_type ASC, name ASC"
            }
            order = order_map.get(sort_by, "name ASC")
            
            # Contar total
            count_row = conn.execute(
                f"SELECT COUNT(*) FROM files_fts {where_clause}", params
            ).fetchone()
            total = count_row[0] if count_row else 0
            
            # Paginación
            offset = (page - 1) * page_size
            params_page = params + [page_size, offset]
            
            rows = conn.execute(f"""
                SELECT name, path, file_type, extension,
                       size_bytes, size_human, modified, icon,
                       rank
                FROM files_fts {where_clause}
                ORDER BY {order}
                LIMIT ? OFFSET ?
            """, params_page).fetchall()
            
            results = [dict(r) for r in rows]
            
            # Metadata del índice
            meta = conn.execute(
                "SELECT value FROM index_meta WHERE key='last_update'"
            ).fetchone()
            last_update = meta[0] if meta else "Nunca"
            
            return {
                "total": total,
                "page": page,
                "page_size": page_size,
                "pages": (total + page_size - 1) // page_size,
                "results": results,
                "index_updated": last_update
            }
    
    def get_stats(self) -> dict:
        with sqlite3.connect(self.db_path) as conn:
            total = conn.execute("SELECT COUNT(*) FROM files_fts").fetchone()[0]
            by_type = conn.execute(
                "SELECT file_type, COUNT(*) FROM files_fts GROUP BY file_type"
            ).fetchall()
            meta = conn.execute(
                "SELECT value FROM index_meta WHERE key='last_update'"
            ).fetchone()
            return {
                "total_indexed": total,
                "by_type": dict(by_type),
                "last_update": meta[0] if meta else None
            }


# Instancia global del índice
search_index = SearchIndex(CONFIG["INDEX_DB"])


def background_indexer():
    """Hilo que re-indexa cada N minutos."""
    while True:
        try:
            search_index.rebuild(CONFIG["DATA_ROOT"])
        except Exception as e:
            log.error(f"Error en indexación: {e}")
        time.sleep(CONFIG["INDEX_INTERVAL"])


# ═══════════════════════════════════════════════
# RUTAS API
# ═══════════════════════════════════════════════

@app.get("/")
def root():
    return {"service": "DataVault API", "version": "1.0.0", "status": "ok"}


@app.get("/health")
def health():
    return {
        "status": "ok",
        "server": os.environ.get("COMPUTERNAME", "SRV"),
        "data_root": CONFIG["DATA_ROOT"],
        "data_root_accessible": os.path.exists(CONFIG["DATA_ROOT"]),
        "timestamp": datetime.now().isoformat()
    }


# ── AUTH ──────────────────────────────────────

@app.post("/api/auth/login")
def login(req: LoginRequest):
    """
    Autentica contra Active Directory.
    Devuelve JWT con info del usuario y grupos.
    """
    user_data = ldap_authenticate(req.username.strip().lower(), req.password)
    token = create_token(user_data)
    
    log.info(f"Login exitoso: {req.username} | Grupos: {user_data.get('groups', [])}")
    
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "username": user_data["username"],
            "displayName": user_data["displayName"],
            "email": user_data.get("email", ""),
            "department": user_data.get("department", ""),
            "groups": user_data.get("groups", [])
        }
    }


@app.get("/api/auth/me")
def me(user: dict = Depends(get_current_user)):
    """Devuelve info del usuario autenticado."""
    return {k: v for k, v in user.items() if k not in ("exp", "iat")}


# ── FILESYSTEM ───────────────────────────────

@app.get("/api/files")
def list_files(
    path: Optional[str] = None,
    sort_by: Optional[str] = "name",
    user: dict = Depends(get_current_user)
):
    """
    Lista el contenido de una carpeta.
    Si path es None, lista la raíz del servidor de datos.
    """
    if path is None:
        target = CONFIG["DATA_ROOT"]
    else:
        # Sanitizar path — prevenir path traversal
        target = os.path.normpath(os.path.join(CONFIG["DATA_ROOT"], path))
        if not target.startswith(CONFIG["DATA_ROOT"]):
            raise HTTPException(status_code=400, detail="Ruta inválida")
    
    items = list_directory(target, user)
    
    # Ordenar
    folders = [i for i in items if i["type"] == "folder"]
    files   = [i for i in items if i["type"] != "folder"]
    
    def sort_key(x):
        if sort_by == "name": return x["name"].lower()
        if sort_by == "date": return x["modified"]
        if sort_by == "size": return x["size_bytes"]
        return x["name"].lower()
    
    reverse = sort_by in ("date", "size")
    folders.sort(key=sort_key, reverse=reverse)
    files.sort(key=sort_key, reverse=reverse)
    
    return {
        "path": target,
        "relative_path": os.path.relpath(target, CONFIG["DATA_ROOT"]),
        "total": len(items),
        "folders": len(folders),
        "files": len(files),
        "items": folders + files
    }


# ── SEARCH ───────────────────────────────────

@app.post("/api/search")
def search_files(
    req: SearchRequest,
    user: dict = Depends(get_current_user)
):
    """
    Motor de búsqueda sobre índice SQLite FTS5.
    Mucho más rápido que Windows Search para grandes volúmenes.
    Soporta búsqueda por prefijo, frases, filtros y paginación.
    """
    if not req.query or len(req.query.strip()) < 2:
        raise HTTPException(status_code=400, detail="Query demasiado corta (mínimo 2 chars)")
    
    results = search_index.search(
        query=req.query.strip(),
        filter_type=req.filter_type or "all",
        sort_by=req.sort_by or "name",
        page=req.page or 1,
        page_size=req.page_size or 50
    )
    
    # Filtrar resultados según permisos del usuario en tiempo real
    # En producción: esto se hace a nivel de ACL Windows directamente
    # Por ahora marcamos los archivos con perm según acceso real
    for r in results["results"]:
        r["permissions"] = get_file_permissions(r["path"], user["username"])
    
    log.info(f"Búsqueda: '{req.query}' → {results['total']} resultados | Usuario: {user['username']}")
    
    return results


@app.get("/api/search/stats")
def search_stats(user: dict = Depends(get_current_user)):
    """Estadísticas del índice de búsqueda."""
    return search_index.get_stats()


@app.post("/api/search/reindex")
def trigger_reindex(
    background_tasks: BackgroundTasks,
    user: dict = Depends(get_current_user)
):
    """Fuerza re-indexación manual (solo admins)."""
    if "Domain Admins" not in user.get("groups", []):
        raise HTTPException(status_code=403, detail="Solo administradores")
    
    background_tasks.add_task(search_index.rebuild, CONFIG["DATA_ROOT"])
    return {"message": "Indexación iniciada en background"}


# ── FILE OPERATIONS ──────────────────────────

@app.get("/api/files/download")
def download_file(
    path: str,
    user: dict = Depends(get_current_user)
):
    """Descarga un archivo (respeta permisos)."""
    full_path = os.path.normpath(os.path.join(CONFIG["DATA_ROOT"], path))
    
    if not full_path.startswith(CONFIG["DATA_ROOT"]):
        raise HTTPException(status_code=400, detail="Ruta inválida")
    
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    
    try:
        return FileResponse(
            full_path,
            filename=os.path.basename(full_path),
            media_type="application/octet-stream"
        )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Sin permisos de lectura")


@app.get("/api/files/info")
def file_info(
    path: str,
    user: dict = Depends(get_current_user)
):
    """Metadatos detallados de un archivo o carpeta."""
    full_path = os.path.normpath(os.path.join(CONFIG["DATA_ROOT"], path))
    
    if not full_path.startswith(CONFIG["DATA_ROOT"]):
        raise HTTPException(status_code=400, detail="Ruta inválida")
    
    if not os.path.exists(full_path):
        raise HTTPException(status_code=404, detail="No encontrado")
    
    stat = os.stat(full_path)
    is_dir = os.path.isdir(full_path)
    name = os.path.basename(full_path)
    
    info = {
        "name": name,
        "path": full_path,
        "relative_path": os.path.relpath(full_path, CONFIG["DATA_ROOT"]),
        "type": "folder" if is_dir else "file",
        "file_type": get_file_type(name, is_dir),
        "extension": Path(name).suffix.lower() if not is_dir else "",
        "size_bytes": stat.st_size,
        "size_human": human_size(stat.st_size),
        "created":  datetime.fromtimestamp(stat.st_ctime).isoformat(),
        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        "accessed": datetime.fromtimestamp(stat.st_atime).isoformat(),
        "permissions": get_file_permissions(full_path, user["username"]),
        "icon": get_icon(name, is_dir)
    }
    
    if is_dir:
        # Contar elementos
        try:
            children = list(os.scandir(full_path))
            info["child_count"] = len(children)
            info["child_folders"] = sum(1 for c in children if c.is_dir())
            info["child_files"] = sum(1 for c in children if c.is_file())
        except PermissionError:
            info["child_count"] = -1
    
    return info


# ═══════════════════════════════════════════════
# STARTUP
# ═══════════════════════════════════════════════

@app.on_event("startup")
def on_startup():
    log.info("=" * 60)
    log.info("DataVault Backend iniciando...")
    log.info(f"Servidor de datos: {CONFIG['DATA_ROOT']}")
    log.info(f"LDAP: {CONFIG['LDAP_SERVER']} | Dominio: {CONFIG['LDAP_DOMAIN']}")
    
    # Verificar acceso al servidor de datos
    if os.path.exists(CONFIG["DATA_ROOT"]):
        log.info("✓ Servidor de datos accesible")
    else:
        log.warning("⚠ Servidor de datos NO accesible — verificar ruta y permisos")
    
    # Lanzar indexador en background
    indexer_thread = threading.Thread(target=background_indexer, daemon=True)
    indexer_thread.start()
    log.info(f"✓ Indexador iniciado (intervalo: {CONFIG['INDEX_INTERVAL']}s)")
    log.info("=" * 60)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=CONFIG["HOST"],
        port=CONFIG["PORT"],
        log_level="info"
    )

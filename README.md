# DataVault — Portal Web de Servidor de Datos Corporativo
## Guía de Instalación y Arquitectura

---

## 📐 Arquitectura General

```
[Browser del usuario]
        │
        ▼  HTTP / HTTPS (puerto 8080)
[FastAPI Backend — Windows Server]
        │
        ├──► [Active Directory / LDAP]  ← Valida usuario/contraseña del dominio
        │
        ├──► [\\SRV-DATOS01\Datos]       ← Lee filesystem con permisos Windows
        │
        └──► [SQLite FTS5 Index]         ← Motor de búsqueda rápido
```

### Flujo de autenticación
```
Usuario ingresa usuario + contraseña
        │
        ▼
Backend hace LDAP Bind contra DC
        │
    ┌───┴───┐
  Éxito   Fallo
    │         └──► 401 Unauthorized
    ▼
Backend obtiene grupos del usuario desde AD
        │
        ▼
Genera JWT con usuario + grupos (expira en 8hs)
        │
        ▼
Frontend guarda JWT, lo envía en cada request
        │
        ▼
Backend usa credenciales del proceso (service account)
para leer filesystem — Windows ACL filtra automáticamente
```

---

## 🛠 Requisitos

### Servidor donde se instala el backend:
- Windows Server 2016+ (o Windows 10/11 si es en el mismo servidor de datos)
- Python 3.10+
- Acceso de red al Controlador de Dominio (puerto 389 LDAP o 636 LDAPS)
- Acceso de red al share de datos (\\SRV-DATOS01\Datos)
- La cuenta de Windows que corra el servicio debe tener acceso de lectura a toda la carpeta de datos

---

## ⚙ Instalación paso a paso

### 1. Instalar Python
```
https://python.org → descargar Python 3.11 para Windows
✓ Marcar "Add to PATH" durante instalación
```

### 2. Crear carpeta del proyecto
```cmd
mkdir C:\DataVault
cd C:\DataVault
```

### 3. Copiar archivos
```
C:\DataVault\
    server.py
    file_explorer.html
    requirements.txt
```

### 4. Instalar dependencias
```cmd
pip install fastapi uvicorn ldap3 python-jose pywin32 watchdog
```

O con requirements.txt:
```cmd
pip install -r requirements.txt
```

### 5. Configurar server.py
Editar la sección CONFIG al inicio del archivo:
```python
CONFIG = {
    "LDAP_SERVER":    "ldap://192.168.1.1",      # IP de tu DC
    "LDAP_DOMAIN":    "CORP.LOCAL",               # Tu dominio
    "LDAP_BASE_DN":   "DC=corp,DC=local",         # Base DN
    "DATA_ROOT":      r"\\SRV-DATOS01\Datos",     # Path del share
    "SECRET_KEY":     "PONER_CLAVE_SECRETA_AQUI", # Cambiar obligatoriamente
    ...
}
```

### 6. Probar manualmente
```cmd
python server.py
```
Abrir navegador: http://localhost:8080

### 7. Instalar como servicio Windows (con NSSM)
```cmd
# Descargar NSSM: https://nssm.cc/download
nssm install DataVaultBackend
# En el wizard:
#   Path: C:\Python311\python.exe
#   Startup dir: C:\DataVault
#   Arguments: server.py
#   Log on: usar service account del dominio con permisos a \\SRV-DATOS01\Datos
```

---

## 🔒 Seguridad

### Cuenta de servicio (recomendado)
Crear en AD una cuenta `svc_datavault` con:
- Solo permiso de lectura en `\\SRV-DATOS01\Datos`
- Sin login interactivo
- Password que no expire
- Correr el servicio Windows con esta cuenta

### HTTPS (producción)
```cmd
# Opción 1: Certificado autofirmado
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem -days 365 -nodes

# Opción 2: Usar IIS o nginx como reverse proxy con certificado del dominio
# IIS → Binding HTTPS → proxy a localhost:8080
```

### Firewall
```
Permitir entrada TCP 8080 solo desde la red interna (192.168.0.0/16)
```

---

## 🔍 Motor de Búsqueda (SQLite FTS5)

### ¿Por qué mejor que Windows Search?
| | Windows Search | DataVault FTS5 |
|---|---|---|
| Latencia | 2-15 segundos | < 50ms |
| Indexación | Continua (consume CPU) | Programada (cada 5 min) |
| Filtros | Básicos | Por tipo, fecha, tamaño |
| API | No | REST JSON |
| Multi-usuario | No | Sí |
| Control | Mínimo | Total |

### Cómo funciona
1. Al iniciar, el backend indexa toda la carpeta de datos en SQLite
2. Crea una tabla FTS5 (Full Text Search) con nombre, path, tipo, fecha
3. Las búsquedas consultan el índice (no el filesystem) → ultrarrápido
4. Cada 5 minutos (configurable), se re-indexa en background sin interrumpir

### Forzar re-indexación manual
```bash
curl -X POST http://localhost:8080/api/search/reindex \
  -H "Authorization: Bearer <token_de_admin>"
```

---

## 📡 Endpoints API

| Método | Endpoint | Descripción |
|--------|----------|-------------|
| POST | /api/auth/login | Login con usuario/contraseña de dominio |
| GET | /api/auth/me | Info del usuario autenticado |
| GET | /api/files | Listar carpeta (con path opcional) |
| GET | /api/files/info | Metadatos de archivo o carpeta |
| GET | /api/files/download | Descargar archivo |
| POST | /api/search | Búsqueda full-text |
| GET | /api/search/stats | Estadísticas del índice |
| POST | /api/search/reindex | Forzar re-indexación (solo admins) |
| GET | /health | Estado del servicio |

### Ejemplo de búsqueda
```bash
curl -X POST http://localhost:8080/api/search \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "factura enero",
    "filter_type": "xls",
    "sort_by": "date",
    "page": 1,
    "page_size": 20
  }'
```

---

## 🚀 Roadmap sugerido

### Fase 1 — MVP (ya entregado)
- [x] Login con dominio
- [x] Explorador de archivos
- [x] Motor de búsqueda FTS5
- [x] Panel de detalles
- [x] Vista lista y grilla
- [x] Filtros por tipo

### Fase 2 — Mejoras
- [ ] Vista previa de PDFs e imágenes inline
- [ ] Upload de archivos (con control de permisos)
- [ ] Historial de archivos recientes por usuario
- [ ] Favoritos/marcadores guardados
- [ ] Notificaciones de cambios en carpetas
- [ ] Búsqueda dentro del contenido de PDFs/DOCx (OCR)

### Fase 3 — Avanzado
- [ ] HTTPS con certificado del dominio
- [ ] Auditoría completa (log de quién accedió a qué)
- [ ] Cuotas de almacenamiento por usuario/grupo
- [ ] Integración con SIEM (syslog)
- [ ] App móvil (React Native usando la misma API)

---

## 🐛 Troubleshooting

**Error LDAP connection refused**
→ Verificar que el DC está en CONFIG["LDAP_SERVER"]
→ Verificar firewall: TCP 389 abierto desde el servidor backend

**Error acceso al share**
→ La cuenta de servicio debe tener permisos en \\SRV-DATOS01\Datos
→ Verificar con: `net use \\SRV-DATOS01\Datos`

**Búsqueda lenta**
→ El índice puede estar desactualizado o muy grande
→ Verificar: GET /api/search/stats
→ Aumentar el intervalo de indexación si hay muchos archivos

**JWT expirado**
→ El token dura 8 horas por defecto
→ El frontend debe re-login al recibir 401

---

*DataVault — Desarrollado para entornos corporativos con Active Directory*

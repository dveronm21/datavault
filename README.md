# DataVault — Portal web para servidor de datos corporativo

Sistema pensado para centralizar el acceso a documentación corporativa desde una interfaz web, integrándose con Active Directory y respetando los permisos existentes del servidor de archivos.

---

## 📐 Arquitectura general

```text
[Navegador del usuario]
        │
        ▼  HTTP / HTTPS (puerto 8080)
[Servidor FastAPI — Windows Server]
        │
        ├──► [Active Directory / LDAP]  ← valida usuario y contraseña del dominio
        │
        ├──► [\\SRV-DATOS01\Datos]       ← accede al sistema de archivos respetando permisos de Windows
        │
        └──► [Índice SQLite FTS5]       ← permite búsquedas rápidas
```

## 🔐 Cómo funciona la autenticación

```text
El usuario ingresa sus credenciales
        │
        ▼
El servidor valida contra Active Directory mediante LDAP
        │
    ┌───┴───┐
  Válido   Rechazado
    │         └──► devuelve error 401
    ▼
Obtiene los grupos del usuario
        │
        ▼
Genera un token JWT con usuario y grupos (duración: 8 horas)
        │
        ▼
La interfaz envía ese token en cada solicitud
        │
        ▼
El servicio accede a los archivos con una cuenta autorizada
```

---

## 🛠 Requisitos

- Windows Server 2016 o superior, o Windows 10/11 para pruebas.
- Python 3.10 o superior.
- Conectividad con el controlador de dominio por LDAP o LDAPS.
- Acceso al recurso compartido de datos.
- Una cuenta de servicio con los permisos estrictamente necesarios.

## ⚙ Instalación

### 1. Instalar Python

Descargar Python 3.11 desde el sitio oficial y habilitar la opción para agregarlo al `PATH` del sistema.

### 2. Crear la carpeta del proyecto

```cmd
mkdir C:\DataVault
cd C:\DataVault
```

### 3. Copiar los archivos

```text
C:\DataVault\
    server.py
    file_explorer.html
    requirements.txt
```

### 4. Instalar dependencias

```cmd
pip install -r requirements.txt
```

### 5. Configurar `server.py`

Editar la sección de configuración del archivo con los datos de cada entorno.

```python
CONFIG = {
    "LDAP_SERVER":    "ldap://192.168.1.1",
    "LDAP_DOMAIN":    "CORP.LOCAL",
    "LDAP_BASE_DN":   "DC=corp,DC=local",
    "DATA_ROOT":      r"\\SRV-DATOS01\Datos",
    "SECRET_KEY":     "CAMBIAR_ESTA_CLAVE",
}
```

> No publicar direcciones reales, credenciales, claves ni información sensible de infraestructura en un repositorio público.

### 6. Probar manualmente

```cmd
python server.py
```

Luego abrir:

```text
http://localhost:8080
```

### 7. Ejecutarlo como servicio de Windows

Puede utilizarse NSSM u otro administrador de servicios para ejecutar DataVault de forma permanente con una cuenta dedicada.

---

## 🔒 Seguridad

### Cuenta de servicio

Se recomienda utilizar una cuenta exclusiva para DataVault con:

- permisos mínimos necesarios;
- acceso solo a las carpetas correspondientes;
- inicio de sesión interactivo deshabilitado;
- contraseña administrada de acuerdo con la política de la organización.

### HTTPS

Para producción se recomienda colocar el servicio detrás de IIS, nginx u otro proxy inverso con un certificado válido.

### Firewall

El puerto utilizado por DataVault debería estar accesible únicamente desde las redes autorizadas.

---

## 🔍 Motor de búsqueda

DataVault utiliza SQLite FTS5 para mantener un índice de archivos y acelerar las consultas.

### Funcionamiento

1. El servicio recorre la ubicación de datos autorizada.
2. Registra nombre, ruta, tipo, fecha y demás metadatos necesarios.
3. Las búsquedas se realizan sobre el índice en lugar de recorrer nuevamente todo el sistema de archivos.
4. El índice puede actualizarse de manera periódica.

## 📡 API

| Método | Ruta | Función |
|---|---|---|
| POST | `/api/auth/login` | Iniciar sesión con credenciales del dominio |
| GET | `/api/auth/me` | Consultar el usuario autenticado |
| GET | `/api/files` | Listar archivos y carpetas |
| GET | `/api/files/info` | Obtener información de un archivo o carpeta |
| GET | `/api/files/download` | Descargar un archivo autorizado |
| POST | `/api/search` | Realizar una búsqueda |
| GET | `/api/search/stats` | Consultar estadísticas del índice |
| POST | `/api/search/reindex` | Volver a generar el índice |
| GET | `/health` | Consultar el estado del servicio |

---

## 🚀 Evolución prevista

### Etapa 1 — Base funcional

- [x] Inicio de sesión con dominio.
- [x] Explorador de archivos.
- [x] Motor de búsqueda FTS5.
- [x] Panel de información.
- [x] Vista de lista y grilla.
- [x] Filtros por tipo de archivo.

### Etapa 2 — Mejoras

- [ ] Vista previa de PDF e imágenes.
- [ ] Carga de archivos con control de permisos.
- [ ] Historial de archivos recientes.
- [ ] Favoritos.
- [ ] Notificaciones por cambios.
- [ ] Búsqueda dentro de documentos.

### Etapa 3 — Entorno corporativo

- [ ] HTTPS con certificado corporativo.
- [ ] Auditoría de accesos.
- [ ] Cuotas de almacenamiento.
- [ ] Integración con SIEM mediante syslog.
- [ ] Cliente móvil utilizando la misma API.

---

## 🧰 Resolución de problemas

**No conecta con LDAP**  
Verificar dirección del controlador de dominio, conectividad y reglas de firewall.

**No puede acceder al recurso compartido**  
Verificar que la cuenta de servicio tenga los permisos adecuados.

**La búsqueda está lenta**  
Revisar el estado del índice y la frecuencia de actualización.

**La sesión expiró**  
El token tiene una duración definida y debe renovarse iniciando sesión nuevamente.

---

<div align="center">

**DataVault**

*Acceso corporativo a información · Active Directory · Seguridad · Búsqueda · Automatización*

**Desarrollado por [Douglas Verón](https://github.com/dveronm21)**

</div>

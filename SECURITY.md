# Configuración de seguridad

Antes de desplegar, configurar SECRET_KEY con al menos 32 caracteres aleatorios
(por ejemplo, generar con `python -c "import secrets; print(secrets.token_hex(32))"`).
Cambiarla invalida las sesiones existentes. No subir .env a Git ni a imágenes.

COOKIE_SECURE=true es el valor predeterminado y requiere HTTPS. Para desarrollo
local por HTTP usar COOKIE_SECURE=false. Las contraseñas nuevas requieren 12
caracteres; las existentes siguen funcionando.

Gunicorn usa un proceso y cuatro hilos. Los límites en memoria se reinician con
el proceso. Antes de escalar procesos configurar RATELIMIT_STORAGE_URI con un
almacenamiento compartido y sus dependencias.

Con TRUST_PROXY=true se confía en un salto de X-Forwarded-For (ProxyFix), así
los límites por IP usan la IP real del cliente. Activarlo solo si la app es
accesible únicamente a través del proxy, como en producción.

PostgreSQL no publica su puerto. El 5001 de la app no es accesible desde
internet (verificado el 14/12/2026); solo lo alcanza Nginx Proxy Manager.

El service worker elimina sus cachés anteriores al activarse. Las páginas
privadas dejan de estar disponibles sin conexión. Abrir la web conectada para
recibir esa actualización en dispositivos que ya tenían instalada la PWA.

## Estado de producción (auditoría del 14/12/2026)

- HTTPS con Let's Encrypt, redirección 80→443 y HSTS. Headers de seguridad presentes.
- La app se conecta con el rol `mobatai_app` (sin superusuario, sin CREATEDB ni
  CREATEROLE), dueño solo de las tablas de la app. `.env` con permisos 640.
- Backup diario 02:30 con `scripts/backup.sh` en `/vps/clientes/backups/movies`,
  14 días de retención, directorio 700. Restauración probada en un contenedor
  descartable.
- `instance/` en el volumen `app_instance`: persisten los snapshots previos a un
  restore y el dataset de IMDb.
- Logs JSON por request (ruta como patrón, sin tokens), con status y ms.

Pendiente: rotar la clave de Google que quedó en el historial de git (`tester.py`,
v1.2) y la contraseña de aplicación de Gmail.

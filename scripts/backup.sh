#!/bin/sh
set -eu
DIR=/vps/clientes/backups/movies
DIAS=14
ARCHIVO="$DIR/movies_$(date +%Y%m%d_%H%M).sql.gz"
umask 077
docker exec mobatai_db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges' | gzip -9 > "$ARCHIVO.tmp"
gzip -t "$ARCHIVO.tmp"
mv "$ARCHIVO.tmp" "$ARCHIVO"
find "$DIR" -name "movies_*.sql.gz" -mtime +$DIAS -delete
echo "$(date "+%F %T") ok $(basename "$ARCHIVO") $(du -h "$ARCHIVO" | cut -f1)"

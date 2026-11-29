# Один воркер: онлайн-поток карты (hub) живёт в памяти процесса.
# --no-access-log: журнал доступа писал бы IP рядом с действиями.
web: uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips='*' --no-access-log

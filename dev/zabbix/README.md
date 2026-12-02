# Локальный Zabbix

Тестовый стенд для разработки. Доступа к корпоративному мониторингу нет — все данные здесь синтетические.

## Запуск

```bash
cp .env.example .env     # один раз
docker compose up -d
```

Первый запуск занимает 2–5 минут: скачиваются образы и создаётся схема БД.

## Адреса

| Что | Адрес |
|---|---|
| Веб-интерфейс | http://localhost:8080 |
| API | http://localhost:8080/api_jsonrpc.php |
| Zabbix server (трапперы) | localhost:10051 |
| Агент | внутри сети, `zabbix-agent:10050` |

Логин по умолчанию: `Admin` / `zabbix`.

## Полезные команды

```bash
docker compose ps                    # статус контейнеров
docker compose logs -f zabbix-server # логи сервера
docker compose down                  # остановить (данные сохранятся)
docker compose down -v               # остановить и удалить данные
```

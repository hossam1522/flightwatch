# ✈️ FlightWatch

**Vigila una ruta, no una pestaña del navegador.** Le dices los aeropuertos, una ventana de fechas aproximada y el precio que estás dispuesto a pagar; FlightWatch lo comprueba cada pocas horas y te avisa cuando aparece algo.

Sin dependencias. Sin clave de API para empezar. Gratis en GitHub Actions.

[English README](README.md) · [Arquitectura](docs/ARCHITECTURE.md)

## Por qué

- **Cero dependencias**: `tomllib`, `sqlite3`, `urllib`, `argparse`. Nada que instalar ni que se rompa.
- **Sin clave para empezar**: el proveedor de Ryanair usa el mismo JSON público que su web, y `googleflights_web` (gratis, sin clave) scrapea la página pública de Google Flights (~1 petición por fecha muestreada, caché de 12 h, solo uso personal). Travelpayouts (token gratis) es el opcional que merece la pena; Amadeus cerró el alta self-service en julio de 2026.
- **Datos de Travelpayouts**: es la caché de Aviasales (precios encontrados por sus usuarios en los últimos 2-7 días), de todas las aerolíneas, con la agencia que los encontró en el campo `gate` (Kiwi.com, Clickavia, Tickets…). **No** es el inventario de Skyscanner ni de Kiwi. "Donde sea" funciona, pero solo a corto plazo.
- **Se acuerda de todo**: precios y avisos en SQLite, así que te dice *"mínimo de los últimos 21 días"*, no lo mismo seis veces al día.
- **Calendario completo**: para una ruta concreta pide a Ryanair **todos los días del mes** (28 tarifas), no las cuatro que devuelve el endpoint de "mejores". "Cualquier día de febrero por menos de 50 €" ve febrero entero.
- **Gratis 24/7**: un workflow de GitHub Actions, estado cacheado entre ejecuciones, avisos por Telegram, ntfy, Discord o webhook.

## Arranque rápido

```bash
git clone https://github.com/hossam1522/flightwatch && cd flightwatch
pip install -e .                    # o: pipx install .
flightwatch init                    # crea config.toml
$EDITOR config.toml                 # rutas, fechas y precio máximo
flightwatch check --dry-run         # mira qué encuentra, sin enviar nada
flightwatch test-notify             # comprueba tu canal
flightwatch check                   # en serio
```

Solo necesita Python 3.11 o superior; no hay nada más que instalar.

## Configuración

```toml
[defaults]
currency = "EUR"
providers = ["ryanair"]
cooldown_hours = 12
drop_percent = 15
max_alerts = 3

[[watch]]
name = "Roma en febrero"
from = "MAD"
to = ["FCO", "CIA"]
date_from = 2027-02-01
date_to = 2027-02-28
round_trip = true
trip_days = [3, 5]
max_price = 45

[[watch]]
name = "Sorpréndeme desde Madrid"   # sin `to` = donde sea
from = "MAD"
date_from = 2027-03-01
date_to = 2027-03-31
max_price = 25
```

| Clave | Tipo | Por defecto | Para qué |
|---|---|---|---|
| `name` | texto | `watch-<n>` | Nombre en avisos e historial |
| `from` | IATA, lista o país | **obligatorio** | Aeropuerto(s) de salida; un país (`ES`) se expande a sus 6 principales |
| `to` | IATA, lista, país o `"ANY"` | cualquiera | Destino(s); un país (`IT`) = cualquier aeropuerto de Italia |
| `date_from` / `date_to` | `AAAA-MM-DD` | **obligatorio** | Ventana de ida |
| `max_price` | número | ninguno | Presupuesto por persona |
| `round_trip` | bool | `false` | Exige vuelta |
| `trip_days` | entero o `[mín, máx]` | ninguno | Noches fuera |
| `return_from` | IATA | ninguno | Open-jaw: vuelves desde otro aeropuerto (exige `round_trip` y `trip_days`) |
| `providers` | lista | `["ryanair"]` | Fuentes a consultar |
| `cooldown_hours` | número | `12` | Silencio entre avisos repetidos |
| `drop_percent` | número | `15` | Bajada mínima para volver a avisar |
| `max_alerts` | entero | `3` | Vuelos más baratos por vigilancia y ejecución |

Una clave desconocida es un error, con sugerencia: `maxprice` → *"did you mean 'max_price'?"*. Mejor fallar al arrancar que vigilar nada en silencio.

## Avisos

Configura el canal que quieras por variables de entorno:

- **Telegram**: `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`
- **Idioma del bot**: `FLIGHTWATCH_LANG=es` (el bot habla inglés por defecto; `es` lo pasa a español)
- **ntfy**: `NTFY_TOPIC` (y opcionalmente `NTFY_SERVER`, `NTFY_TOKEN`)
- **Discord**: `DISCORD_WEBHOOK_URL`
- **Webhook/Slack**: `WEBHOOK_URL`

Todos los canales configurados reciben el aviso; si uno falla, los demás siguen.

## Bot de Telegram

El repo trae un bot que envuelve el mismo motor en un chat: cada usuario crea sus alertas con botones y recibe los avisos ahí mismo. Sin app, sin tienda, sin registro.

```bash
# 1. Habla con @BotFather en Telegram → /newbot → copia el token
export TELEGRAM_BOT_TOKEN=123456:AAH…

# 2. Arráncalo (long polling, no necesita URL pública)
python -m flightwatch bot --data-dir ./bot-data
```

Con Docker:

```bash
docker build -t flightwatch:latest .
docker run -d --name flightwatch-bot --restart unless-stopped \
  -e TELEGRAM_BOT_TOKEN=123456:AAH… \
  -v "$PWD/bot-data:/data" flightwatch:latest bot --data-dir /data
```

Qué ve el usuario:

```
/new
  ¿Desde qué aeropuerto sales?        → Madrid
  ¿A dónde vamos?                     → Roma  (o «Donde sea»)
  ¿Para qué mes?                      → marzo (o botón)
  ¿Presupuesto máximo por persona?    → 45
  ¿Ida y vuelta o solo ida?           → [Solo ida] [3-5 noches] [6-8 noches]
  ✅ Alerta guardada — MAD → FCO · mar 2027
```

| Comando | Para qué |
|---|---|
| `/new` | Crear una alerta paso a paso (acepta ciudades, no hace falta el código) |
| `/list` | Ver, pausar, buscar o borrar cada alerta |
| `/check` | Buscar ya en todas las activas |
| `/status` | Intervalo, alertas activas, proveedores listos, último chequeo y mejor precio visto |
| `/interval 60` | Cada cuántos minutos reviso ese chat (30–1440) |
| `/borrar` | Borrar tus alertas, historial y registro |
| `/cancel`, `/help` | Cancelar lo que estabas escribiendo / ver la ayuda |

Detalles que importan si lo autohospedas:

- **Un proceso, dos hilos**: long polling para las conversaciones y un hilo que cada minuto revisa los chats a los que les toca.
- **Cada chat, aislado**: las suscripciones viven en `bot-data/bot.sqlite3`; el historial y el dedupe de precios, en `bot-data/chats/<chat_id>.sqlite3`. Dos personas vigilando la misma ruta no comparten estado.
- **Inglés por defecto, español con `FLIGHTWATCH_LANG=es`**: el bot habla inglés por defecto; `FLIGHTWATCH_LANG=es` lo cambia a español (avisos e interfaz). Las descripciones de los comandos en el menú de Telegram se configuran en BotFather, no desde este código.
- **Nada se pierde**: una alerta solo se marca como enviada cuando un canal la acepta; si Telegram falla, se reintenta en el siguiente ciclo.

## Gratis cada dos horas

1. Haz fork del repo.
2. Añade los secretos en **Settings → Secrets and variables → Actions**.
3. Crea la **variable** de repositorio `FLIGHTWATCH_ENABLED` con valor `true`: hasta entonces el schedule no hace nada, así ningún fork empieza a fallar cada dos horas.
4. Edita `config.toml` y haz commit. El workflow `check.yml` se ejecuta cada dos horas y a mano.

El historial viaja entre ejecuciones en la caché de Actions, así que los duplicados siguen filtrados.

Con tu propio servidor, una línea de cron:

```cron
17 */2 * * * cd /srv/flightwatch && python -m flightwatch check >> watch.log 2>&1
```

## Cuándo avisa

- **Es nuevo**: ese vuelo en esas fechas nunca se ha avisado, **o**
- **Ha bajado de verdad**: al menos `drop_percent` respecto al último precio avisado, y o ha pasado el `cooldown_hours` o la bajada es el doble (una caída real rompe el silencio).

## CLI

```
flightwatch init                     config.toml de ejemplo
flightwatch check [-w NOMBRE] [-n] [--json]
flightwatch history [-w NOMBRE] [--lows]
flightwatch providers                qué necesita cada fuente
flightwatch doctor [--live]          valida config, estado y canales
flightwatch test-notify              envía un aviso de prueba
flightwatch bot [--data-dir DIR] [--interval 120] [--once]
```

Códigos de salida: `0` todo bien, `1` error, `2` hay avisos (útil en scripts).

## Notas

- Los precios son **por persona**, tal y como los da el proveedor. Sin conversión de divisa ni equipaje.
- No reserva: cada aviso lleva un enlace a Google Flights.
- El endpoint de Ryanair y la página de Google Flights son públicos pero no son una API; úsalos con cabeza (cada horas, no cada segundo) y para uso personal.
- Tests: `python -m unittest discover -s tests -t . -v` (297 tests, sin red).

Licencia MIT.

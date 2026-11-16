# ✈️ FlightWatch

**Vigila una ruta, no una pestaña del navegador.** Le dices los aeropuertos, una ventana de fechas aproximada y el precio que estás dispuesto a pagar; FlightWatch lo comprueba cada pocas horas y te avisa cuando aparece algo.

Sin dependencias. Sin scraping de HTML. Sin clave de API para empezar. Gratis en GitHub Actions.

[English README](README.md) · [Arquitectura](docs/ARCHITECTURE.md)

## Por qué

- **Cero dependencias**: `tomllib`, `sqlite3`, `urllib`, `argparse`. Nada que instalar ni que se rompa.
- **Sin clave para empezar**: el proveedor de Ryanair usa el mismo JSON público que su web. Travelpayouts (token gratis) es el opcional que merece la pena; Amadeus cerró el alta self-service en julio de 2026.
- **Datos de Travelpayouts**: es la caché de Aviasales (precios encontrados por sus usuarios en los últimos 2-7 días), de todas las aerolíneas, con la agencia que los encontró en el campo `gate` (Kiwi.com, Clickavia, Tickets…). **No** es el inventario de Skyscanner ni de Kiwi. "Donde sea" funciona, pero solo a corto plazo.
- **Se acuerda de todo**: precios y avisos en SQLite, así que te dice *"mínimo de los últimos 21 días"*, no lo mismo seis veces al día.
- **Calendario completo**: para una ruta concreta pide a Ryanair **todos los días del mes** (28 tarifas), no las cuatro que devuelve el endpoint de "mejores". "Cualquier día de febrero por menos de 50 €" ve febrero entero.
- **Gratis 24/7**: un workflow de GitHub Actions, estado cacheado entre ejecuciones, avisos por Telegram, ntfy, Discord o webhook.

## Arranque rápido

```bash
git clone https://github.com/hossam/flightwatch && cd flightwatch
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
- **Avisos en español**, CLI en inglés por defecto.
- **Nada se pierde**: una alerta solo se marca como enviada cuando un canal la acepta; si Telegram falla, se reintenta en el siguiente ciclo.

## Uso comercial

El código es MIT; los **datos** no son tuyos para revenderlos. Cada proveedor declara su licencia y `FLIGHTWATCH_MODE=commercial` solo ejecuta los que lo permiten:

- `travelpayouts` — **oficial (programa de afiliados)**: permitido. Configura `TRAVELPAYOUTS_MARKER` para que los enlaces lleven tu id y cobres la reserva.
- `amadeus` — oficial con contrato enterprise (el alta self-service cerró en 2026).
- `ryanair` — **no oficial**: endpoint público de ryanair.com sin licencia para redistribuir. Solo uso personal; en modo comercial se omite y lo avisa.

```bash
FLIGHTWATCH_MODE=commercial flightwatch providers   # ryanair aparece como "blocked"
FLIGHTWATCH_MODE=commercial flightwatch check        # ryanair se salta, travelpayouts sigue
```

Si algún día quieres cobrar: 1) afiliados de Travelpayouts (gratis y legal hoy), 2) API de partner de Skyscanner o afiliados de Kiwi (solicitud y reglas de atribución; ahí sí hay inventario en vivo), 3) **nunca** scraping de Google Flights o Skyscanner: rompe cada semana, incumple sus términos y es lo primero que mira una tienda de apps o un abogado. Y antes de cobrar: frescura del precio (una tarifa cacheada puede haber volado) y política de privacidad si guardas datos.

### Cobrar por las reservas: el Partner ID (antes "marker")

Travelpayouts te lo asigna al registrarte, no hay que crearlo: está en la esquina inferior izquierda del panel. Se pone en `TRAVELPAYOUTS_MARKER` y todos los enlaces de los avisos lo llevan, así que una reserva dentro de los 30 días de cookie se te acredita:

```bash
export TRAVELPAYOUTS_MARKER=123456
export TRAVELPAYOUTS_SUBID=telegram_bot   # opcional: "marker=123456.telegram_bot"
```

El SubID separa estadísticas por superficie (`telegram_bot`, `canal`, `web`); solo admite letras, números y `_`. Sin marker los enlaces funcionan pero no cobra nadie.

## Canal público: chollos generales, no alertas privadas

El bot atiende a una persona; un canal te da audiencia. `flightwatch publish` publica un resumen diario con lo más barato desde los aeropuertos que elijas — chollos generales del tipo "desde Madrid esta semana: Oporto 19 €", no las alertas de nadie.

```bash
export CHANNEL_ID=@alabaja_chollos     # canal público, con el bot como administrador
export CHANNEL_ORIGINS=MAD,AGP,SVQ
export CHANNEL_HOUR=9                  # diario, hora del servidor
export TRAVELPAYOUTS_MARKER=806700
export TRAVELPAYOUTS_SUBID=canal       # así las visitas del canal salen aparte

flightwatch publish --dry-run          # ver el resumen de hoy
flightwatch publish                    # publicarlo
```

Con `CHANNEL_ID` puesto, el propio bot lo publica cada día (sin cron). Cada oferta lleva enlace con `marker.subid`, no se repite nada publicado en los últimos 7 días y cada post acaba con "precios vistos hoy, sujetos a disponibilidad".

Dos avisos honestos: **Ryanair no paga comisión** (su enlace va a una búsqueda de Aviasales con tu marker y solo gana si Aviasales vende esa ruta con otra aerolínea), y **un canal sin audiencia no genera nada**: esto es publicar, mandan la frecuencia y la calidad de las ofertas.

## Gratis cada dos horas

1. Haz fork del repo.
2. Añade los secretos en **Settings → Secrets and variables → Actions**.
3. Edita `config.toml` y haz commit. El workflow `check.yml` se ejecuta cada dos horas y a mano.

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
- El endpoint de Ryanair es público pero no documentado; úsalo con cabeza (cada horas, no cada segundo) y para uso personal.
- Tests: `python -m unittest discover -s tests -t . -v` (244 tests, sin red).

Licencia MIT.

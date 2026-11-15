# ✈️ FlightWatch

**Vigila una ruta, no una pestaña del navegador.** Le dices los aeropuertos, una ventana de fechas aproximada y el precio que estás dispuesto a pagar; FlightWatch lo comprueba cada pocas horas y te avisa cuando aparece algo.

Sin dependencias. Sin scraping de HTML. Sin clave de API para empezar. Gratis en GitHub Actions.

[English README](README.md) · [Arquitectura](docs/ARCHITECTURE.md)

## Por qué

- **Cero dependencias**: `tomllib`, `sqlite3`, `urllib`, `argparse`. Nada que instalar ni que se rompa.
- **Sin clave para empezar**: el proveedor de Ryanair usa el mismo JSON público que su web. Travelpayouts y Amadeus son opcionales.
- **Se acuerda de todo**: precios y avisos en SQLite, así que te dice *"mínimo de los últimos 21 días"*, no lo mismo seis veces al día.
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
| `from` | IATA o lista | **obligatorio** | Aeropuerto(s) de salida |
| `to` | IATA, lista, `"ANY"` u omitido | cualquiera | Destino(s) |
| `date_from` / `date_to` | `AAAA-MM-DD` | **obligatorio** | Ventana de ida |
| `max_price` | número | ninguno | Presupuesto por persona |
| `round_trip` | bool | `false` | Exige vuelta |
| `trip_days` | entero o `[mín, máx]` | ninguno | Noches fuera |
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
```

Códigos de salida: `0` todo bien, `1` error, `2` hay avisos (útil en scripts).

## Notas

- Los precios son **por persona**, tal y como los da el proveedor. Sin conversión de divisa ni equipaje.
- No reserva: cada aviso lleva un enlace a Google Flights.
- El endpoint de Ryanair es público pero no documentado; úsalo con cabeza (cada horas, no cada segundo) y para uso personal.
- Tests: `python -m unittest discover -s tests -t . -v` (111 tests, sin red).

Licencia MIT.

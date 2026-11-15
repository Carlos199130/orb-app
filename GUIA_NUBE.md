# Funcionar en la nube, sin instalar nada (GitHub Actions + Telegram)

Todo se hace desde el navegador (y el móvil para Telegram). GitHub ejecuta la app gratis cada día de mercado:

| Hora España* | Qué pasa |
|---|---|
| 15:17 | Arranca, carga el histórico y espera la apertura |
| 15:35 | 📊 Te llega la **propuesta**: niveles de entrada en largo/corto, stop, objetivo y tamaño |
| 15:35–16:30 | 🚀 Te avisa si se activa la **entrada** (y la orden en Alpaca, si lo activas) |
| hasta 16:45 | ✅/❌ Te avisa si la operación ya se ha cerrado |
| 21:55 | 📒 **Resumen del día** con el resultado de cada activo; se guarda en `data/historial.csv` |

\*Con el horario normal. Las semanas en que España y EE. UU. cambian de hora en fechas distintas, todo va una hora antes; la app lo ajusta sola.

---

## Paso 1 · Bot de Telegram (5 min, en el móvil)
1. En Telegram busca **@BotFather** → escribe `/newbot` → ponle un nombre (p. ej. `orb_carlos_bot`).
2. Te da un **token** (algo como `7012345678:AAH...`). Guárdalo.
3. Busca tu bot nuevo y escríbele "hola".
4. En el navegador abre `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` (cambia `<TU_TOKEN>`).
   Busca `"chat":{"id":` → ese número es tu **chat id**.

## Paso 2 · Alpaca, datos y cuenta de prueba (5 min, recomendado)
1. Regístrate gratis en **alpaca.markets**.
2. Arriba a la izquierda elige **Paper Trading** → en la página principal, **API Keys → Generate New Keys**.
3. Guarda la **Key** y el **Secret** (el secreto solo se ve una vez).

Sin Alpaca también funciona con datos de Yahoo, pero Yahoo a veces bloquea a los servidores de GitHub.

## Paso 3 · Cuenta de GitHub (2 min)
Regístrate gratis en **github.com**.

## Paso 4 · Subir la app
- **Opción fácil:** conecta GitHub en claude.ai (Ajustes → Conectores → GitHub) y dile a Claude que lo suba. Crea el repositorio
  y sube todo.
- **Opción manual:** en GitHub, **New repository** → nombre `orb-app` → **Public** → *Create*. Luego
  *uploading an existing file* y arrastra **todo el contenido** de la carpeta `orb_app` (incluida la carpeta `.github`).

> Repositorio **público**: las ejecuciones de GitHub son gratis e ilimitadas. Las claves NO quedan a la vista (van en Secrets,
> paso 5). Con un repositorio privado el plan gratuito da 2.000 minutos al mes, y esta app usa unos 2.300.

## Paso 5 · Guardar las claves (3 min)
En el repositorio: **Settings → Secrets and variables → Actions → New repository secret**, una por una:

| Name | Valor |
|---|---|
| `TELEGRAM_BOT_TOKEN` | token del paso 1 |
| `TELEGRAM_CHAT_ID` | chat id del paso 1 |
| `ALPACA_API_KEY` | Key del paso 2 |
| `ALPACA_SECRET_KEY` | Secret del paso 2 |

## Paso 6 · Probar ya
Pestaña **Actions** → si lo pide, *I understand my workflows, enable them* → **ORB diario** → **Run workflow** → modo `demo`
→ **Run**. En 1–2 minutos te llegan por Telegram los avisos de un día simulado. A partir de ahí funciona solo cada día laborable.

## Paso 7 (opcional) · El panel en el móvil
1. Entra en **share.streamlit.io** con tu cuenta de GitHub → **Create app** → elige el repositorio `orb-app`, archivo `app.py`.
2. En **Advanced settings → Secrets** pega:
   ```
   ALPACA_API_KEY = "tu key"
   ALPACA_SECRET_KEY = "tu secret"
   ```
3. **Deploy**. Tendrás una dirección web con el backtest, los gráficos y el histórico diario.

---

## Cambiar la configuración
Edita `data/settings.json` en GitHub (icono del lápiz) o pídeselo a Claude. Lo más habitual:
- `"tickers": ["QQQ", "SPY"]` → activos a vigilar
- `"or_minutes": 5` → minutos de la vela de apertura (5, 15, 30, 60)
- `"risk_per_trade": 2.0` → riesgo por operación
- `"execute_orders": false` → `true` para que envíe órdenes a la cuenta de **prueba** de Alpaca

## Cosas a saber
- GitHub a veces lanza las tareas programadas con unos minutos de retraso. Por eso arranca a las 9:17 NY.
- GitHub pausa las tareas programadas si un repositorio pasa 60 días sin cambios. El histórico diario se guarda en el
  repositorio cada día, así que no debería pasar. Si pasara, en **Actions** aparece un botón para reactivarlas.
- Herramienta educativa, no es asesoramiento financiero. Empieza en cuenta de prueba.

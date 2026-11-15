# ORB 9:30 NY – app de ruptura del rango de apertura

Aplicación completa para la estrategia de la primera vela de Nueva York (Opening Range Breakout):

- **Backtest** con datos históricos de 1 o 5 minutos: win rate, profit factor, drawdown, Sharpe, curva de capital.
- **Motor en vivo**: cada día laborable espera a la apertura (15:30 España; cambia sola con el horario de verano),
  calcula el rango, te manda la **propuesta** (niveles de entrada, stop, objetivo y tamaño), te avisa cuando hay **entrada**
  y cuando se **cierra**, y opcionalmente **envía las órdenes** a tu cuenta de prueba de Alpaca. Cierra todo a las 15:55 NY.
- **Panel** en el navegador: configuración, gráfico de velas de cada día con el rango, VWAP, EMA 20 y entradas/salidas,
  registro de operaciones y avisos.

> Herramienta educativa. No es asesoramiento financiero. Empieza siempre en cuenta de prueba.

---

## ¿Sin Python o sin poder instalar nada?
Usa la versión en la nube: **[GUIA_NUBE.md](GUIA_NUBE.md)** (GitHub Actions + Telegram, todo desde el navegador).

## Puesta en marcha en tu ordenador (una sola vez, ~10 minutos)

1. **Instala Python 3.11 o superior** desde python.org (en Windows marca *"Add Python to PATH"*).
2. **Crea tu cuenta gratis en Alpaca** (alpaca.markets) → entra en *Paper Trading* → *API Keys* → *Generate*.
3. **Crea tu bot de Telegram** (opcional pero recomendado para recibir los avisos en el móvil):
   - En Telegram habla con **@BotFather** → `/newbot` → te da un *token*.
   - Escribe cualquier cosa a tu bot nuevo y abre en el navegador `https://api.telegram.org/bot<TOKEN>/getUpdates`;
     el número que aparece en `"chat":{"id": ...}` es tu *chat id*.
4. **Doble clic en `iniciar.bat`** (Windows) o **`iniciar.command`** (Mac). La primera vez instala todo.
   Se crea un archivo `.env`: ábrelo con el Bloc de notas, pega las claves de Alpaca y de Telegram, guarda,
   cierra las ventanas y vuelve a hacer doble clic en `iniciar`.

Listo. Se abren dos cosas:
- **Motor ORB** (ventana negra): no la cierres; es la que vigila el mercado cada día.
- **Panel** en el navegador (http://localhost:8501).

El ordenador tiene que estar encendido (y sin suspender) de 15:20 a 22:05 hora de España los días de mercado.
Si prefieres no depender de tu ordenador, se puede subir a un servidor pequeño en la nube; el código no cambia.

---

## Uso diario

No tienes que hacer nada. Recibirás por Telegram:

1. 🟡 *Inicio*: qué activos vigila y en qué modo.
2. 📊 *Propuesta* (al cerrar el rango): máximo, mínimo, a qué nivel entrar en largo o en corto, stop, objetivo y tamaño.
3. 🚀 *Señal*: la entrada se ha activado (y, si está activado, la orden enviada a Alpaca).
4. ✅/❌ *Salida*: objetivo, stop o cierre de fin de día, con el P&L.
5. 📒 *Resumen del día*.

En el panel, pestaña **En vivo**, tienes el histórico de avisos y operaciones del motor.

## Configuración

En la barra lateral del panel ajustas todo (activos, minutos del rango, tipo de entrada, filtros, stop, objetivo,
riesgo por operación…). Pulsa **💾 Guardar para el motor en vivo** y reinicia el motor para que lo use.

Valores con los que viene: QQQ y SPY, primera vela de **5 minutos**, entrada por **cierre de vela** fuera del rango,
stop al otro lado del rango, objetivo **2R**, entradas hasta las 10:30 NY, riesgo **2** por operación, **solo avisos**
(sin enviar órdenes).

### Sobre arriesgar 2 por operación
Con QQQ o SPY el rango de 5 minutos suele medir 1–4 $, así que 2 $ de riesgo equivalen a menos de 1 acción.
- En **avisos** y en el **backtest** se usa el tamaño exacto (fraccionado).
- Al **enviar órdenes**, Alpaca exige acciones enteras en órdenes con stop y objetivo: con *"Si sale < 1 acción, enviar 1"*
  activado se manda 1 acción y el aviso te dice cuál es el riesgo real. Por eso se recomienda la cuenta de **prueba**.

## Backtest
Pestaña **Backtest** → elige *Alpaca* (varios años de velas de 1 minuto con la cuenta gratuita), *Yahoo* (solo 7 días en 1m / 59 en 5m)
o *Demo* (datos inventados solo para ver cómo funciona). Pulsa **Ejecutar backtest**.
Prueba distintas configuraciones y mira la pestaña **Gráfico del día** para revisar operaciones concretas.

Supuestos del backtest: entra al cierre de la vela de ruptura (o al tocar el nivel en modo *tick*); si en una misma vela
se tocan stop y objetivo se cuenta el stop (conservador); un hueco que salta el stop sale al precio de apertura;
una operación al día por activo.

## Probar sin esperar al lunes
```
python run_live.py --demo
```
Simula un día completo con datos inventados en unos segundos y envía los avisos (incluido Telegram si está configurado).

## Estructura
```
orb_app/
├── app.py              Panel (Streamlit)
├── run_live.py         Motor en vivo (y --demo)
├── iniciar.bat / iniciar.command   Arranque con doble clic
├── .env.example        Plantilla de claves
├── data/settings.json  Configuración guardada desde el panel
├── data/orb.db         Base de datos (velas en caché, avisos, operaciones)
├── orb/
│   ├── config.py       Parámetros de la estrategia
│   ├── indicators.py   VWAP, EMA, ATR
│   ├── strategy.py     Lógica ORB de un día (común a backtest y vivo)
│   ├── backtest.py     Backtester y métricas
│   ├── data.py         Alpaca / Yahoo / demo
│   ├── db.py           SQLite
│   ├── broker.py       Órdenes en Alpaca
│   ├── notifier.py     Telegram / Discord / webhook
│   └── live.py         Motor en vivo
└── tests/              Pruebas (pytest)
```

## Pasar a dinero real (cuando los números lo justifiquen)
1. En Alpaca genera claves de la cuenta real y ponlas en `.env`.
2. En el panel: marca **Enviar órdenes a Alpaca**, desmarca **Cuenta de PRUEBA**, guarda y reinicia el motor.
Hazlo solo después de semanas de resultados en prueba que te convenzan.

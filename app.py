"""Panel ORB: backtest, gráfico del día, señales en vivo y conexiones.   streamlit run app.py"""
from __future__ import annotations

import math
from dataclasses import asdict

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from orb import data as datamod, db  # noqa: E402
from orb.backtest import run_backtest, prepare  # noqa: E402
from orb.config import StrategyConfig, AppSettings, load_settings, save_settings, NY_TZ  # noqa: E402
from orb.notifier import notify, channels  # noqa: E402

st.set_page_config(page_title="ORB 9:30 NY", page_icon="📈", layout="wide")

saved_cfg, saved_app = load_settings()

# ───────────── Barra lateral: configuración ─────────────
with st.sidebar:
    st.header("⚙️ Configuración")
    tickers_txt = st.text_input("Activos (separados por coma)", ", ".join(saved_app.tickers))
    tickers = [t.strip().upper() for t in tickers_txt.split(",") if t.strip()]

    st.subheader("Rango de apertura")
    or_minutes = st.selectbox("Minutos del rango", [5, 15, 30, 60], index=[5, 15, 30, 60].index(saved_cfg.or_minutes)
                              if saved_cfg.or_minutes in (5, 15, 30, 60) else 1)
    trigger = st.radio("Entrada", ["close", "tick"], index=["close", "tick"].index(saved_cfg.trigger),
                       format_func=lambda x: "Cierre de vela fuera del rango" if x == "close" else "En cuanto toca el nivel",
                       horizontal=False)
    direction = st.selectbox("Dirección", ["both", "long", "short"], index=["both", "long", "short"].index(saved_cfg.direction),
                             format_func={"both": "Largos y cortos", "long": "Solo largos", "short": "Solo cortos"}.get)
    entry_cutoff = st.text_input("Hora límite para entrar (NY)", saved_cfg.entry_cutoff)

    st.subheader("Filtros")
    use_range_filter = st.checkbox("Filtrar por tamaño del rango (% del ATR diario)", saved_cfg.use_range_filter)
    c1, c2 = st.columns(2)
    min_r = c1.number_input("Mín. %", 0.0, 500.0, float(saved_cfg.min_range_atr_pct), 5.0, disabled=not use_range_filter)
    max_r = c2.number_input("Máx. %", 0.0, 500.0, float(saved_cfg.max_range_atr_pct), 5.0, disabled=not use_range_filter)
    use_volume_filter = st.checkbox("Exigir volumen en la vela de ruptura", saved_cfg.use_volume_filter)
    vol_pct = st.number_input("Volumen ≥ % de la media del rango", 0.0, 1000.0, float(saved_cfg.volume_mult_pct), 10.0,
                              disabled=not use_volume_filter)
    trend_filter = st.selectbox("Filtro de tendencia", ["none", "vwap", "ema20"],
                                index=["none", "vwap", "ema20"].index(saved_cfg.trend_filter),
                                format_func={"none": "Ninguno", "vwap": "A favor del VWAP", "ema20": "A favor de la EMA 20"}.get)

    st.subheader("Salidas")
    stop_mode = st.selectbox("Stop loss", ["opposite", "mid", "atr"], index=["opposite", "mid", "atr"].index(saved_cfg.stop_mode),
                             format_func={"opposite": "Otro lado del rango", "mid": "Mitad del rango", "atr": "Múltiplo del ATR"}.get)
    stop_atr_mult = st.number_input("Múltiplo ATR (si stop = ATR)", 0.5, 10.0, float(saved_cfg.stop_atr_mult), 0.5,
                                    disabled=stop_mode != "atr")
    rr = st.number_input("Objetivo (R:B). 0 = sin objetivo", 0.0, 10.0, float(saved_cfg.rr), 0.5)
    use_trailing = st.checkbox("Trailing stop", saved_cfg.use_trailing)
    trailing_r = st.number_input("Distancia trailing (en R)", 0.25, 5.0, float(saved_cfg.trailing_r), 0.25, disabled=not use_trailing)
    eod = st.text_input("Cierre obligatorio (NY)", saved_cfg.eod_flatten)

    st.subheader("Riesgo")
    risk = st.number_input("Riesgo por operación", 0.5, 100000.0, float(saved_cfg.risk_per_trade), 0.5)
    fractional = st.checkbox("Permitir tamaños fraccionados", saved_cfg.fractional)
    commission = st.number_input("Comisión por operación (ida+vuelta)", 0.0, 100.0, float(saved_cfg.commission_per_trade), 0.1)
    capital = st.number_input("Capital inicial (backtest)", 10.0, 1e9, float(saved_app.initial_capital), 100.0)

    cfg = StrategyConfig(or_minutes=or_minutes, trigger=trigger, direction=direction, entry_cutoff=entry_cutoff,
                         use_range_filter=use_range_filter, min_range_atr_pct=min_r, max_range_atr_pct=max_r,
                         use_volume_filter=use_volume_filter, volume_mult_pct=vol_pct, trend_filter=trend_filter,
                         stop_mode=stop_mode, stop_atr_mult=stop_atr_mult, rr=rr, use_trailing=use_trailing,
                         trailing_r=trailing_r, eod_flatten=eod, risk_per_trade=risk, fractional=fractional,
                         commission_per_trade=commission, atr_days=saved_cfg.atr_days, rvol_days=saved_cfg.rvol_days)
    cfg_error = None
    try:
        cfg.validate()
    except Exception as e:
        cfg_error = str(e)
        st.error(cfg_error)

    st.subheader("Motor en vivo")
    execute = st.checkbox("Enviar órdenes a Alpaca", saved_app.execute_orders,
                          help="Si está desmarcado, el motor solo avisa.")
    paper = st.checkbox("Cuenta de PRUEBA (paper)", saved_app.paper_trading)
    if execute and not paper:
        st.warning("⚠️ Órdenes con DINERO REAL.")
    min_one = st.checkbox("Si sale < 1 acción, enviar 1", saved_app.min_one_share,
                          help="Alpaca pide acciones enteras en órdenes con stop y objetivo. Con 1 acción el riesgo real será mayor que el elegido.")
    bar_minutes = st.selectbox("Velas", [1, 5], index=[1, 5].index(saved_app.bar_minutes) if saved_app.bar_minutes in (1, 5) else 0,
                               format_func=lambda m: f"{m} minuto{'s' if m > 1 else ''}")
    app_settings = AppSettings(tickers=tickers, bar_minutes=bar_minutes, paper_trading=paper, execute_orders=execute,
                               min_one_share=min_one, poll_seconds=saved_app.poll_seconds, initial_capital=capital)
    if st.button("💾 Guardar para el motor en vivo", disabled=cfg_error is not None, width="stretch"):
        save_settings(cfg, app_settings)
        st.success("Guardado. El motor lo usará en su próximo día (reinícialo para aplicarlo ya).")


# ───────────── Datos ─────────────
@st.cache_data(show_spinner=False, ttl=3600)
def load(ticker: str, days: int, bar: int, source: str):
    return datamod.get_history(ticker, days, bar, source)


def money(x):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:,.2f}"


st.title("📈 ORB – ruptura del rango de apertura (9:30 NY)")
src_default = "alpaca" if datamod.has_alpaca() else "demo"
tab_bt, tab_chart, tab_live, tab_conn = st.tabs(["🧪 Backtest", "🕯️ Gráfico del día", "📡 En vivo", "🔌 Conexiones"])

# ───────────── Backtest ─────────────
with tab_bt:
    c1, c2, c3, c4 = st.columns([1, 1, 1, 1])
    source = c1.selectbox("Datos", ["alpaca", "yahoo", "demo"], index=["alpaca", "yahoo", "demo"].index(src_default),
                          format_func={"alpaca": "Alpaca (recomendado)", "yahoo": "Yahoo (máx. 7 días en 1m / 59 en 5m)",
                                       "demo": "Demo sintética"}.get)
    days = c2.number_input("Días hacia atrás", 5, 1500, 120 if source != "yahoo" else 30, 5)
    bt_bar = c3.selectbox("Velas del backtest", [1, 5], index=0 if source != "yahoo" else 1)
    run = c4.button("▶️ Ejecutar backtest", type="primary", width="stretch", disabled=cfg_error is not None)
    if source == "alpaca" and not datamod.has_alpaca():
        st.info("Añade tus claves de Alpaca en el archivo .env para usar datos reales (ver pestaña Conexiones).")
    if source == "demo":
        st.caption("⚠️ Datos inventados para probar la app: sus resultados NO dicen nada del mercado real.")

    if run:
        data, errors = {}, []
        with st.spinner("Descargando datos y simulando…"):
            for t in tickers:
                try:
                    df, used = load(t, int(days), int(bt_bar), source)
                    if df.empty:
                        errors.append(f"{t}: sin datos")
                    else:
                        data[t] = df
                except Exception as e:
                    errors.append(f"{t}: {e}")
            for e in errors:
                st.warning(e)
            if data:
                st.session_state["bt"] = run_backtest(data, cfg, capital)
                st.session_state["bt_data"] = data
                st.session_state["bt_cfg"] = asdict(cfg)

    res = st.session_state.get("bt")
    if res is not None:
        m = res.metrics
        if m.get("operaciones", 0) == 0:
            st.warning(f"Ninguna operación en {m.get('dias_analizados', 0)} días con esta configuración.")
        else:
            k = st.columns(6)
            k[0].metric("P&L total", money(m["pnl_total"]), f"{m['rentabilidad']:.1%}")
            k[1].metric("Win rate", f"{m['win_rate']:.1%}", f"{m['operaciones']} operaciones")
            k[2].metric("Profit factor", "∞" if math.isinf(m["profit_factor"]) else f"{m['profit_factor']:.2f}")
            k[3].metric("Máx. drawdown", money(m["max_drawdown"]), f"{m['max_drawdown_pct']:.1f}%")
            k[4].metric("Sharpe (anual)", f"{m['sharpe']:.2f}")
            k[5].metric("R medio", f"{m['r_medio']:+.2f}R", f"esperanza {money(m['esperanza'])}")

            eq = res.equity
            fig = go.Figure()
            fig.add_bar(x=eq["fecha"], y=eq["pnl_dia"], name="P&L del día",
                        marker_color=["#2e9e44" if v >= 0 else "#d64545" for v in eq["pnl_dia"]], yaxis="y2", opacity=0.55)
            fig.add_scatter(x=eq["fecha"], y=eq["equity"], name="Capital", line=dict(color="#2f6fdb", width=2))
            fig.update_layout(height=380, margin=dict(l=10, r=10, t=30, b=10), title="Curva de capital",
                              yaxis=dict(title="Capital"), yaxis2=dict(title="P&L día", overlaying="y", side="right",
                                                                       showgrid=False),
                              legend=dict(orientation="h", y=-0.15))
            st.plotly_chart(fig, width="stretch")

            cA, cB = st.columns([2, 1])
            with cA:
                st.subheader("Operaciones")
                tdf = res.trades.copy()
                for c in ("entrada_hora", "salida_hora"):
                    tdf[c] = pd.to_datetime(tdf[c]).dt.strftime("%Y-%m-%d %H:%M")
                st.dataframe(tdf.style.format({"entrada": "{:.2f}", "stop_inicial": "{:.2f}", "objetivo": "{:.2f}",
                                               "cantidad": "{:.3f}", "salida": "{:.2f}", "pnl": "{:+.2f}", "r": "{:+.2f}"},
                                              na_rep="–"),
                             width="stretch", height=360)
                st.download_button("⬇️ Descargar operaciones (CSV)", res.trades.to_csv(index=False).encode("utf-8"),
                                   "orb_operaciones.csv", "text/csv")
            with cB:
                st.subheader("Por activo")
                by = res.trades.groupby("ticker").agg(operaciones=("pnl", "size"), pnl=("pnl", "sum"),
                                                      win_rate=("pnl", lambda s: (s > 0).mean()), r_medio=("r", "mean"))
                st.dataframe(by.style.format({"pnl": "{:+.2f}", "win_rate": "{:.1%}", "r_medio": "{:+.2f}"}),
                             width="stretch")
                st.subheader("Días sin operar")
                nd = res.days[res.days["status"] != "trade"]["reason"].value_counts().rename("días")
                st.dataframe(nd, width="stretch")

# ───────────── Gráfico del día ─────────────
with tab_chart:
    res = st.session_state.get("bt")
    data = st.session_state.get("bt_data")
    if res is None:
        st.info("Ejecuta primero un backtest para ver cada día en el gráfico.")
    else:
        c1, c2 = st.columns(2)
        t_sel = c1.selectbox("Activo", list(data.keys()))
        dd = res.days[res.days["ticker"] == t_sel]
        labels = {}
        for _, r in dd.iloc[::-1].iterrows():
            tr = res.trades[(res.trades["ticker"] == t_sel) & (res.trades["fecha"] == r["date"])]
            tag = f"{r['date']} · " + (f"{tr.iloc[0]['direccion']} {tr.iloc[0]['pnl']:+.2f}" if len(tr) else r["reason"])
            labels[tag] = r["date"]
        d_sel = labels[c2.selectbox("Día", list(labels.keys()))]
        bars = prepare(data[t_sel])
        day = bars[bars.index.date == pd.Timestamp(d_sel).date()]
        row = dd[dd["date"] == d_sel].iloc[0]
        tr = res.trades[(res.trades["ticker"] == t_sel) & (res.trades["fecha"] == d_sel)]

        fig = go.Figure(go.Candlestick(x=day.index, open=day["open"], high=day["high"], low=day["low"], close=day["close"],
                                       name=t_sel, increasing_line_color="#2e9e44", decreasing_line_color="#d64545"))
        fig.add_scatter(x=day.index, y=day["vwap"], name="VWAP", line=dict(color="#a35bd6", width=1.5))
        fig.add_scatter(x=day.index, y=day["ema20"], name="EMA 20", line=dict(color="#e08a1e", width=1))
        if row["or_high"] is not None and not pd.isna(row["or_high"]):
            x0 = pd.Timestamp(f"{d_sel} 09:30", tz=NY_TZ)
            x1 = x0 + pd.Timedelta(minutes=cfg.or_minutes)
            fig.add_shape(type="rect", x0=x0, x1=x1, y0=row["or_low"], y1=row["or_high"],
                          fillcolor="rgba(240,200,40,0.25)", line=dict(width=0))
            fig.add_hline(y=row["or_high"], line=dict(color="#2e9e44", dash="dot"), annotation_text="OR máx.")
            fig.add_hline(y=row["or_low"], line=dict(color="#d64545", dash="dot"), annotation_text="OR mín.")
        if len(tr):
            t0 = tr.iloc[0]
            long = t0["direccion"] == "long"
            fig.add_scatter(x=[t0["entrada_hora"]], y=[t0["entrada"]], mode="markers", name="Entrada",
                            marker=dict(symbol="triangle-up" if long else "triangle-down", size=14,
                                        color="#2e9e44" if long else "#d64545", line=dict(color="black", width=1)))
            fig.add_scatter(x=[t0["salida_hora"]], y=[t0["salida"]], mode="markers", name=f"Salida ({t0['motivo_salida']})",
                            marker=dict(symbol="x", size=13, color="black"))
            fig.add_hline(y=t0["stop_inicial"], line=dict(color="#d64545", width=1), annotation_text="Stop")
            if t0["objetivo"] is not None and not pd.isna(t0["objetivo"]):
                fig.add_hline(y=t0["objetivo"], line=dict(color="#2f6fdb", width=1), annotation_text="Objetivo")
        fig.update_layout(height=560, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10),
                          title=f"{t_sel} · {d_sel} (hora NY)", legend=dict(orientation="h", y=-0.08))
        st.plotly_chart(fig, width="stretch")
        info = {"Rango": money(row["or_range"]), "RVOL": "–" if pd.isna(row["rvol"]) else f"{row['rvol']:.2f}",
                "% del ATR": "–" if pd.isna(row["range_atr_pct"]) else f"{row['range_atr_pct']:.0f}%",
                "Resultado": (f"{tr.iloc[0]['pnl']:+.2f} ({tr.iloc[0]['r']:+.2f}R)" if len(tr) else row["reason"])}
        for col, (k_, v_) in zip(st.columns(4), info.items()):
            col.metric(k_, v_)

# ───────────── En vivo ─────────────
with tab_live:
    st.markdown("El motor en vivo se arranca aparte (`iniciar_motor`) y se queda vigilando cada día laborable. "
                "Aquí ves lo que ha avisado y operado.")
    if st.button("🔄 Actualizar"):
        st.rerun()
    from orb.live import HISTORY_CSV
    if HISTORY_CSV.exists():
        hist = pd.read_csv(HISTORY_CSV)
        st.subheader("Histórico diario (motor en la nube)")
        ops = hist[hist["resultado"] == "operación"] if "resultado" in hist else hist.iloc[0:0]
        if not ops.empty:
            k = st.columns(4)
            k[0].metric("P&L acumulado", money(ops["pnl"].sum()))
            k[1].metric("Operaciones", len(ops))
            k[2].metric("Win rate", f"{(ops['pnl'] > 0).mean():.1%}")
            k[3].metric("Días registrados", hist["fecha"].nunique())
            daily = ops.groupby("fecha")["pnl"].sum().reset_index()
            daily["acumulado"] = daily["pnl"].cumsum()
            fig = go.Figure()
            fig.add_bar(x=daily["fecha"], y=daily["pnl"], name="P&L día",
                        marker_color=["#2e9e44" if v >= 0 else "#d64545" for v in daily["pnl"]])
            fig.add_scatter(x=daily["fecha"], y=daily["acumulado"], name="Acumulado", line=dict(color="#2f6fdb", width=2))
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h", y=-0.2))
            st.plotly_chart(fig, width="stretch")
        st.dataframe(hist.sort_values(["fecha", "ticker"], ascending=[False, True]), width="stretch")
    sig = db.signals(300)
    lt = db.live_trades()
    if not lt.empty:
        st.subheader("Operaciones del motor")
        st.dataframe(lt, width="stretch")
        closed = lt.dropna(subset=["pnl"])
        if not closed.empty:
            k = st.columns(3)
            k[0].metric("P&L acumulado (simulado)", money(closed["pnl"].sum()))
            k[1].metric("Operaciones cerradas", len(closed))
            k[2].metric("Win rate", f"{(closed['pnl'] > 0).mean():.1%}")
    st.subheader("Avisos")
    if sig.empty:
        st.info("Aún no hay avisos. Arranca el motor (o prueba `python run_live.py --demo`).")
    else:
        for _, r in sig.iterrows():
            with st.container(border=True):
                st.caption(f"{pd.Timestamp(r['created_at']).tz_convert('Europe/Madrid'):%d/%m %H:%M} España · {r['ticker']} · {r['kind']}")
                st.text(r["message"])

# ───────────── Conexiones ─────────────
with tab_conn:
    st.subheader("Estado")
    st.write(("✅" if datamod.has_alpaca() else "❌") + " Alpaca (datos y órdenes)")
    st.write("Canales de aviso activos: " + ", ".join(channels()))
    if datamod.has_alpaca() and st.button("Probar conexión con Alpaca"):
        try:
            from orb.broker import AlpacaBroker
            st.success(AlpacaBroker(paper=paper).account_summary())
        except Exception as e:
            st.error(f"Error: {e}")
    if st.button("Enviar aviso de prueba"):
        notify("✅ Prueba del panel ORB: los avisos funcionan.")
        st.success("Enviado a: " + ", ".join(channels()))
    st.markdown("""
**Cómo conectar** (edita el archivo `.env` en la carpeta de la app y reinicia):
- **Alpaca**: crea una cuenta gratis en alpaca.markets → *Paper Trading* → *API Keys* → copia la clave y el secreto en `ALPACA_API_KEY` y `ALPACA_SECRET_KEY`.
- **Telegram**: habla con *@BotFather* → `/newbot` → copia el token en `TELEGRAM_BOT_TOKEN`. Escribe algo a tu bot y abre
  `https://api.telegram.org/bot<TOKEN>/getUpdates` para ver tu `chat id` → `TELEGRAM_CHAT_ID`.
- **Discord** (opcional): URL de un webhook del canal en `DISCORD_WEBHOOK_URL`.
""")

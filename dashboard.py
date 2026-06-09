import glob
import json
import os
import sqlite3

import streamlit as st
import pandas as pd

DB_PATH = "data/jobs.db"
LOG_DIR = "logs"

st.set_page_config(page_title="Job Agent", page_icon="🎯", layout="wide")
st.title("🎯 Job Agent Dashboard")


def load_jobs() -> pd.DataFrame:
    if not os.path.exists(DB_PATH):
        return pd.DataFrame()
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM jobs ORDER BY match_score DESC, found_at DESC", conn)
    conn.close()
    if "missing_skills" in df.columns:
        df["missing_skills"] = df["missing_skills"].apply(
            lambda x: ", ".join(json.loads(x)) if x else ""
        )
    return df


def set_status(job_id: int, status: str):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
    conn.commit()
    conn.close()


def load_credentials() -> pd.DataFrame:
    if not os.path.exists(DB_PATH):
        return pd.DataFrame()
    conn = sqlite3.connect(DB_PATH)
    try:
        df = pd.read_sql_query("SELECT domain, email, created_at FROM platform_credentials", conn)
    except Exception:
        df = pd.DataFrame()
    conn.close()
    return df


def latest_log() -> str:
    files = sorted(glob.glob(os.path.join(LOG_DIR, "*.log")))
    if not files:
        return "Log dosyası bulunamadı."
    with open(files[-1], encoding="utf-8") as f:
        lines = f.readlines()
    return "".join(lines[-200:])


STATUS_ICON = {"new": "🟡", "applied": "✅", "ignored": "⛔", "rejected": "❌"}

df = load_jobs()

# ── Sidebar ──────────────────────────────────────────────────────────
with st.sidebar:
    st.header("Filtreler")
    if not df.empty:
        statuses = ["Tümü"] + sorted(df["status"].unique().tolist())
        sel_status = st.selectbox("Durum", statuses, index=1 if "new" in df["status"].values else 0)
        sources = ["Tümü"] + sorted(df["source"].unique().tolist())
        sel_source = st.selectbox("Platform", sources)
        min_score = st.slider("Min puan", 0, 100, 60)
    else:
        sel_status, sel_source, min_score = "Tümü", "Tümü", 0

    st.divider()
    st.header("Özet")
    if not df.empty:
        for s, icon in STATUS_ICON.items():
            count = len(df[df["status"] == s])
            if count:
                st.metric(f"{icon} {s.capitalize()}", count)

# ── Sekmeler ─────────────────────────────────────────────────────────
tab1, tab2, tab3, tab4 = st.tabs(["🔗 Başvur", "📊 İstatistikler", "🔐 Hesaplar", "📄 Loglar"])

# ══════════════════════════════════════════════════════════════════════
# Tab 1 — Başvuru linkleri
# ══════════════════════════════════════════════════════════════════════
with tab1:
    if df.empty:
        st.info("Veritabanında ilan yok. `python main.py --phase scrape` çalıştır.")
    else:
        filtered = df.copy()
        if sel_status != "Tümü":
            filtered = filtered[filtered["status"] == sel_status]
        if sel_source != "Tümü":
            filtered = filtered[filtered["source"] == sel_source]
        filtered = filtered[filtered["match_score"] >= min_score]

        st.caption(f"**{len(filtered)} ilan** — puana göre sıralı. Linke tıkla → LinkedIn'de Başvur butonuna bas.")

        for _, row in filtered.iterrows():
            score = int(row["match_score"]) if row["match_score"] else 0
            icon  = STATUS_ICON.get(row["status"], "?")
            url   = row.get("url", "")

            # Renk: puana göre
            if score >= 80:
                bar_color = "🟢"
            elif score >= 65:
                bar_color = "🟡"
            else:
                bar_color = "🔴"

            with st.container():
                col1, col2, col3, col4 = st.columns([5, 2, 1, 2])

                with col1:
                    if url:
                        st.markdown(f"### [{row['title']}]({url})")
                    else:
                        st.markdown(f"### {row['title']}")
                    st.caption(f"🏢 {row['company']}  &nbsp;|&nbsp;  📍 {row.get('location','')}  &nbsp;|&nbsp;  📡 {row['source']}")

                with col2:
                    st.metric("Eşleşme", f"{bar_color} {score}/100")

                with col3:
                    st.metric("Durum", f"{icon}")

                with col4:
                    if url:
                        st.link_button("🔗 LinkedIn'de Aç", url, use_container_width=True)
                    # Manuel durum güncelle
                    new_status = st.selectbox(
                        "Durum güncelle",
                        ["—", "applied", "ignored", "new"],
                        key=f"status_{row['id']}",
                        label_visibility="collapsed"
                    )
                    if new_status != "—":
                        set_status(int(row["id"]), new_status)
                        st.rerun()

                if row.get("missing_skills"):
                    st.caption(f"⚠️ Eksik: {row['missing_skills']}")

                st.divider()

# ══════════════════════════════════════════════════════════════════════
# Tab 2 — İstatistikler
# ══════════════════════════════════════════════════════════════════════
with tab2:
    if df.empty:
        st.info("Veri yok.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Toplam", len(df))
        c2.metric("🟡 Bekleyen", len(df[df["status"] == "new"]))
        c3.metric("✅ Başvurulan", len(df[df["status"] == "applied"]))
        c4.metric("Ort. Puan", f"{df[df['match_score']>0]['match_score'].mean():.0f}" if len(df[df['match_score']>0]) else "—")

        col1, col2 = st.columns(2)
        with col1:
            st.subheader("Durum Dağılımı")
            st.bar_chart(df["status"].value_counts())
        with col2:
            st.subheader("Platform Dağılımı")
            st.bar_chart(df["source"].value_counts())

        st.subheader("Puan Dağılımı")
        score_df = df[df["match_score"] > 0]["match_score"]
        if not score_df.empty:
            st.bar_chart(score_df.value_counts().sort_index())

# ══════════════════════════════════════════════════════════════════════
# Tab 3 — Hesaplar
# ══════════════════════════════════════════════════════════════════════
with tab3:
    st.subheader("Kayıtlı Platform Hesapları")
    creds = load_credentials()
    if creds.empty:
        st.info("Henüz hiçbir platforma kayıt yapılmadı.")
    else:
        st.dataframe(creds, use_container_width=True)
    st.caption("Şifreler burada gösterilmez.")

# ══════════════════════════════════════════════════════════════════════
# Tab 4 — Loglar
# ══════════════════════════════════════════════════════════════════════
with tab4:
    st.subheader("Son Çalıştırma Logları")
    if st.button("🔄 Yenile"):
        st.rerun()
    st.code(latest_log(), language="log")

import streamlit as st
import pandas as pd
from openai import OpenAI
import snowflake.connector

# ---------------- PAGE CONFIG ----------------
st.set_page_config(page_title="Snowflake ETL Mapping Generator", page_icon="❄️", layout="wide")
st.title("❄️ Snowflake ETL Mapping Sheet Generator")

# ---------------- OPENAI CLIENT ----------------
client = OpenAI(api_key=st.secrets["OPENAI_API_KEY"])

# ---------------- SNOWFLAKE CONNECTION ----------------
try:
    #st.write("Available secrets keys:", list(st.secrets.keys()))

    conn = snowflake.connector.connect(
        user=st.secrets["SNOWFLAKE_USER"],
        password=st.secrets["SNOWFLAKE_PASSWORD"],
        account=st.secrets["SNOWFLAKE_ACCOUNT"],
        host=st.secrets["SNOWFLAKE_HOST"],
        warehouse=st.secrets["SNOWFLAKE_WAREHOUSE"],
        database=st.secrets["SNOWFLAKE_DATABASE"],
        schema=st.secrets["SNOWFLAKE_SCHEMA"],
        role=st.secrets["SNOWFLAKE_ROLE"]
    )
    cur = conn.cursor()
    cur.execute("select current_account(), current_region()")
    st.success(f"✅ Connected to Snowflake: {cur.fetchall()}")
except Exception as e:
    st.error(f"Snowflake connection failed: {e}")
    conn = None

# ---------------- READ STAGE SCHEMA ----------------
def get_stage_schema():
    """Pull table and column metadata from Snowflake information_schema"""
    query = f"""
    SELECT table_name, column_name, data_type
    FROM {st.secrets["SNOWFLAKE_DATABASE"]}.information_schema.columns
    WHERE table_schema = '{st.secrets["SNOWFLAKE_SCHEMA"]}'
    ORDER BY table_name, ordinal_position
    """
    return pd.read_sql(query, conn)

stage_df = pd.DataFrame()
if conn:
    try:
        stage_df = get_stage_schema()
        st.subheader("📂 Stage Layer Schema from Snowflake")
        st.dataframe(stage_df)

        # Optional: display grouped by table for readability
        tables = stage_df.groupby("TABLE_NAME")["COLUMN_NAME"].apply(list).reset_index()
        st.json(tables.to_dict(orient="records"))
    except Exception as e:
        st.error(f"Schema fetch failed: {e}")

# ---------------- USER INPUT ----------------
st.subheader("🎯 Describe Target Silver Layer Requirement")
silver_req = st.text_area(
    "Enter target table definition or transformation requirement",
    """
Example: Create silver.sales_summary aggregated by store_id, product_id 
with total_quantity, total_sales_amount
"""
)

# ---------------- GPT MAPPING GENERATION ----------------
if st.button("Generate Mapping Sheet"):
    if stage_df.empty:
        st.error("No stage schema available. Please check Snowflake connection.")
    else:
        with st.spinner("Asking GPT-4o-mini to create mapping sheet..."):
            schema_text = stage_df.to_csv(index=False)

            prompt = f"""
You are a senior data analyst.
You have the following Stage layer schema from Snowflake:
{schema_text}

User wants this Silver Layer Definition:
{silver_req}

Generate a detailed Source-to-Target ETL Mapping Sheet in markdown with columns:
- Source Table
- Source Column
- Transformation Logic
- Target Table
- Target Column
"""
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": prompt}],
                temperature=0
            )
            mapping_markdown = response.choices[0].message.content

            # ✅ Save in session state
            st.session_state["mapping_markdown"] = mapping_markdown

            st.markdown("### 📝 Generated Mapping Sheet")
            st.markdown(mapping_markdown)

            # Parse Markdown into dataframe
            def parse_markdown_table(md_text: str) -> pd.DataFrame:
                lines = [line.strip() for line in md_text.split("\n") if "|" in line]
                if len(lines) < 2:
                    return pd.DataFrame()
                header = [h.strip() for h in lines[0].split("|")[1:-1]]
                rows = []
                for line in lines[2:]:
                    if not line.strip() or line.startswith("|-"):
                        continue
                    row = [c.strip() for c in line.split("|")[1:-1]]
                    rows.append(row)
                return pd.DataFrame(rows, columns=header)

            df = parse_markdown_table(mapping_markdown)
            if not df.empty:
                st.dataframe(df)
                csv = df.to_csv(index=False)
                st.download_button("⬇️ Download Mapping Sheet CSV", csv, "mapping_sheet.csv", "text/csv")


st.info("⚡ Next Step: Use mapping sheet to generate Silver Layer loading SQL.")

#---------- DropDown --------------
st.subheader("⚙️ Choose SQL Output Type")
sql_type = st.selectbox(
    "Select what you want to generate:",
    ["VIEW", "INSERT", "TASK"],
    index=1  # default = INSERT
)


# ---------------- SQL GENERATION ----------------
if st.button("Generate SQL Loading Script"):
    if stage_df.empty:
        st.error("No stage schema available. Please check Snowflake connection.")
    elif "mapping_markdown" not in st.session_state:
        st.error("No mapping sheet found. Please generate mapping first.")
    else:
        with st.spinner(f"Asking GPT-4o-mini to create {sql_type} script..."):
            mapping_text = st.session_state["mapping_markdown"]

            sql_prompt = f"""
You are a senior Snowflake SQL expert.
We have Stage schema:
{stage_df.to_csv(index=False)}

We have this Source-to-Target Mapping Sheet:
{mapping_text}

Generate a {sql_type} script for Snowflake to load data into the Bronze layer.
Requirements:
- If VIEW: generate CREATE OR REPLACE VIEW ... AS SELECT ... , View name will be vw_ target table name 
- If INSERT: generate CREATE TABLE ... (if not exists) and INSERT INTO ... SELECT ...
- If TASK: generate CREATE OR REPLACE TASK ... that runs INSERT INTO ... SELECT ... on a schedule
"""
            sql_response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": sql_prompt}],
                temperature=0
            )
            sql_code = sql_response.choices[0].message.content

            st.markdown(f"### 🛠️ Generated {sql_type} Script")
            st.code(sql_code, language="sql")

            st.download_button(f"⬇️ Download {sql_type} Script", sql_code, f"bronze_load_{sql_type.lower()}.sql", "text/sql")

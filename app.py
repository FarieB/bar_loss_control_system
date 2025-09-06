"""
Bar Loss Control System (Streamlit + SQLite)

- Stores data in SQLite (bar_loss_control.db)
- Imports CSVs for Stock, Sales, Cash, Bottles (from employee forms)
- Provides data entry forms (manual) and bulk CSV import
- Generates reports:
    * Product performance (sales, revenue, profit)
    * Discrepancies (cash & stock vs sales reconciliation)
- Supports multiple outlets and employees
"""

import streamlit as st
import sqlite3
import pandas as pd
import io
from datetime import datetime, date
import os
from typing import Tuple

DB_PATH = "bar_loss_control.db"

# -----------------------
# Database initialization
# -----------------------
def get_conn():
    return sqlite3.connect(DB_PATH, check_same_thread=False)

def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript("""
    -- products
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sku TEXT UNIQUE,
        name TEXT,
        category TEXT,
        unit TEXT,
        pack_size INTEGER,
        cost_per_unit REAL DEFAULT 0,
        sell_price_per_unit REAL DEFAULT 0,
        requires_returnable INTEGER DEFAULT 0,
        deposit_per_bottle REAL DEFAULT 0
    );

    -- outlets
    CREATE TABLE IF NOT EXISTS outlets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE,
        name TEXT,
        location TEXT
    );

    -- employees
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        empcode TEXT UNIQUE,
        name TEXT,
        role TEXT,
        phone TEXT
    );

    -- stock logs
    CREATE TABLE IF NOT EXISTS stock_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        outlet_id INTEGER,
        handover_emp INTEGER,
        takeover_emp INTEGER,
        log_date TEXT,
        sku TEXT,
        product_name TEXT,
        opening_stock INTEGER DEFAULT 0,
        purchases INTEGER DEFAULT 0,
        transfers_in INTEGER DEFAULT 0,
        transfers_out INTEGER DEFAULT 0,
        closing_stock INTEGER DEFAULT 0,
        handover_sign TEXT,
        takeover_sign TEXT
    );

    -- sales logs
    CREATE TABLE IF NOT EXISTS sales_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        outlet_id INTEGER,
        handover_emp INTEGER,
        takeover_emp INTEGER,
        log_date TEXT,
        sku TEXT,
        product_name TEXT,
        units_sold INTEGER DEFAULT 0,
        cost_per_unit REAL DEFAULT 0,
        sell_price_per_unit REAL DEFAULT 0,
        requires_returnable INTEGER DEFAULT 0,
        deposit_per_bottle REAL DEFAULT 0
    );

    -- cash logs
    CREATE TABLE IF NOT EXISTS cash_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        outlet_id INTEGER,
        handover_emp INTEGER,
        takeover_emp INTEGER,
        log_date TEXT,
        opening_balance REAL DEFAULT 0,
        sales REAL DEFAULT 0,
        bottle_deposits_in REAL DEFAULT 0,
        bottle_deposits_out REAL DEFAULT 0,
        closing_balance REAL DEFAULT 0,
        handover_sign TEXT,
        takeover_sign TEXT
    );

    -- bottle logs
    CREATE TABLE IF NOT EXISTS bottle_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        outlet_id INTEGER,
        handover_emp INTEGER,
        takeover_emp INTEGER,
        log_date TEXT,
        opening_empties INTEGER DEFAULT 0,
        empties_received INTEGER DEFAULT 0,
        deposit_cash_received REAL DEFAULT 0,
        deposit_cash_refunded REAL DEFAULT 0,
        closing_empties INTEGER DEFAULT 0,
        handover_sign TEXT,
        takeover_sign TEXT
    );
    """)
    conn.commit()
    conn.close()

# -----------------------
# Utility: read table to df
# -----------------------
def sql_df(query: str) -> pd.DataFrame:
    conn = get_conn()
    df = pd.read_sql_query(query, conn)
    conn.close()
    return df

# -----------------------
# CSV import helpers
# -----------------------
def ingest_products_df(df: pd.DataFrame):
    conn = get_conn()
    cur = conn.cursor()
    for _, r in df.iterrows():
        sku = str(r.get('SKU') or r.get('sku') or '').strip()
        if sku == '':
            continue
        cur.execute("""
        INSERT OR REPLACE INTO products
        (sku,name,category,unit,pack_size,cost_per_unit,sell_price_per_unit,requires_returnable,deposit_per_bottle)
        VALUES (?,?,?,?,?,?,?,?,?)
        """, (
            sku,
            r.get('ProductName') or r.get('name'),
            r.get('Category'),
            r.get('Unit'),
            int(r.get('PackSize') or 0),
            float(r.get('CostPerUnit') or 0),
            float(r.get('SellPricePerUnit') or 0),
            1 if str(r.get('RequiresReturnableBottle') or '').strip().upper() in ('Y','YES','1','TRUE') else 0,
            float(r.get('DepositPerBottle') or 0)
        ))
    conn.commit()
    conn.close()

def ingest_outlets_df(df: pd.DataFrame):
    conn = get_conn()
    cur = conn.cursor()
    for _, r in df.iterrows():
        code = str(r.get('Code') or r.get('code') or '').strip()
        if code == '':
            continue
        cur.execute("INSERT OR REPLACE INTO outlets (code,name,location) VALUES (?,?,?)",
                    (code, r.get('Name') or r.get('name'), r.get('Location') or r.get('location')))
    conn.commit()
    conn.close()

def ingest_employees_df(df: pd.DataFrame):
    conn = get_conn()
    cur = conn.cursor()
    for _, r in df.iterrows():
        emp = str(r.get('EmpCode') or r.get('empcode') or '')
        if emp == '':
            continue
        cur.execute("INSERT OR REPLACE INTO employees (empcode,name,role,phone) VALUES (?,?,?,?)",
                    (emp, r.get('Name') or r.get('name'),
                     r.get('Role') or r.get('role'),
                     r.get('Phone') or r.get('phone')))
    conn.commit()
    conn.close()

# -----------------------
# Generic ingestion from forms
# -----------------------
def ingest_stock_sheet(df: pd.DataFrame, meta: dict):
    conn = get_conn()
    cur = conn.cursor()
    outlet_id = None
    if meta.get('outlet_code'):
        cur.execute("SELECT id FROM outlets WHERE code=?", (meta['outlet_code'],))
        r = cur.fetchone()
        outlet_id = r[0] if r else None

    def emp_id(code):
        if not code: return None
        cur.execute("SELECT id FROM employees WHERE empcode=?", (code,))
        rr = cur.fetchone()
        return rr[0] if rr else None

    handover_id = emp_id(meta.get('handover_empcode'))
    takeover_id = emp_id(meta.get('takeover_empcode'))
    log_date = meta.get('date') or date.today().isoformat()

    for _, r in df.iterrows():
        sku = str(r.get('SKU') or r.get('sku') or '')
        if sku == '':
            continue
        cur.execute("""
            INSERT INTO stock_logs
            (outlet_id,handover_emp,takeover_emp,log_date,sku,product_name,
             opening_stock,purchases,transfers_in,transfers_out,closing_stock,
             handover_sign,takeover_sign)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            outlet_id, handover_id, takeover_id, log_date,
            sku, r.get('ProductName') or r.get('productname'),
            int(r.get('OpeningStock') or 0),
            int(r.get('Purchases') or 0),
            int(r.get('TransfersIn') or 0),
            int(r.get('TransfersOut') or 0),
            int(r.get('ClosingStock') or 0),
            r.get('HandoverSign'), r.get('TakeoverSign')
        ))
    conn.commit()
    conn.close()

def ingest_sales_sheet(df: pd.DataFrame, meta: dict):
    conn = get_conn()
    cur = conn.cursor()
    outlet_id = None
    if meta.get('outlet_code'):
        cur.execute("SELECT id FROM outlets WHERE code=?", (meta['outlet_code'],))
        rr = cur.fetchone()
        outlet_id = rr[0] if rr else None

    def emp_id(code):
        if not code: return None
        cur.execute("SELECT id FROM employees WHERE empcode=?", (code,))
        r = cur.fetchone()
        return r[0] if r else None

    handover_id = emp_id(meta.get('handover_empcode'))
    takeover_id = emp_id(meta.get('takeover_empcode'))
    log_date = meta.get('date') or date.today().isoformat()

    for _, r in df.iterrows():
        sku = str(r.get('SKU') or r.get('sku') or '')
        if sku == '':
            continue
        cur.execute("""
            INSERT INTO sales_logs
            (outlet_id,handover_emp,takeover_emp,log_date,sku,product_name,
             units_sold,cost_per_unit,sell_price_per_unit,requires_returnable,deposit_per_bottle)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (
            outlet_id, handover_id, takeover_id, log_date,
            sku, r.get('ProductName') or r.get('productname'),
            int(r.get('Units Sold') or r.get('UnitsSold') or 0),
            float(r.get('CostPerUnit') or 0),
            float(r.get('SellPricePerUnit') or 0),
            1 if str(r.get('RequiresReturnableBottle') or '').strip().upper() in ('Y','YES','1','TRUE') else 0,
            float(r.get('DepositPerBottle') or 0)
        ))
    conn.commit()
    conn.close()

def ingest_cash_sheet(df: pd.DataFrame, meta: dict):
    conn = get_conn()
    cur = conn.cursor()
    outlet_id = None
    if meta.get('outlet_code'):
        cur.execute("SELECT id FROM outlets WHERE code=?", (meta['outlet_code'],))
        rr = cur.fetchone()
        outlet_id = rr[0] if rr else None

    def emp_id(code):
        if not code: return None
        cur.execute("SELECT id FROM employees WHERE empcode=?", (code,))
        r = cur.fetchone()
        return r[0] if r else None

    handover_id = emp_id(meta.get('handover_empcode'))
    takeover_id = emp_id(meta.get('takeover_empcode'))
    log_date = meta.get('date') or date.today().isoformat()

    for _, r in df.iterrows():
        cur.execute("""
            INSERT INTO cash_logs
            (outlet_id,handover_emp,takeover_emp,log_date,
             opening_balance,sales,bottle_deposits_in,bottle_deposits_out,closing_balance,
             handover_sign,takeover_sign)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (
            outlet_id, handover_id, takeover_id, log_date,
            float(r.get('OpeningBalance') or 0),
            float(r.get('Sales') or 0),
            float(r.get('BottleDepositsIn') or 0),
            float(r.get('BottleDepositsOut') or 0),
            float(r.get('ClosingBalance') or 0),
            r.get('HandoverSign'), r.get('TakeoverSign')
        ))
    conn.commit()
    conn.close()

def ingest_bottles_sheet(df: pd.DataFrame, meta: dict):
    conn = get_conn()
    cur = conn.cursor()
    outlet_id = None
    if meta.get('outlet_code'):
        cur.execute("SELECT id FROM outlets WHERE code=?", (meta['outlet_code'],))
        rr = cur.fetchone()
        outlet_id = rr[0] if rr else None

    def emp_id(code):
        if not code: return None
        cur.execute("SELECT id FROM employees WHERE empcode=?", (code,))
        r = cur.fetchone()
        return r[0] if r else None

    handover_id = emp_id(meta.get('handover_empcode'))
    takeover_id = emp_id(meta.get('takeover_empcode'))
    log_date = meta.get('date') or date.today().isoformat()

    for _, r in df.iterrows():
        cur.execute("""
            INSERT INTO bottle_logs
            (outlet_id,handover_emp,takeover_emp,log_date,
             opening_empties,empties_received,deposit_cash_received,deposit_cash_refunded,closing_empties,
             handover_sign,takeover_sign)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (
            outlet_id, handover_id, takeover_id, log_date,
            int(r.get('OpeningEmpties') or 0),
            int(r.get('EmptiesReceived') or 0),
            float(r.get('DepositCashReceived') or 0),
            float(r.get('DepositCashRefunded') or 0),
            int(r.get('ClosingEmpties') or 0),
            r.get('HandoverSign'), r.get('TakeoverSign')
        ))
    conn.commit()
    conn.close()

# -----------------------
# Reporting functions
# -----------------------
def report_product_performance(start_date: str, end_date: str) -> pd.DataFrame:
    sql = f"""
        SELECT s.log_date, s.sku, s.product_name, s.units_sold,
               s.sell_price_per_unit, s.cost_per_unit, o.name AS outlet_name
        FROM sales_logs s
        LEFT JOIN outlets o ON o.id = s.outlet_id
        WHERE s.log_date BETWEEN '{start_date}' AND '{end_date}'
    """
    df = sql_df(sql)
    if df.empty:
        return pd.DataFrame()

    df['revenue'] = df['units_sold'] * df['sell_price_per_unit']
    df['cost'] = df['units_sold'] * df['cost_per_unit']
    df['profit'] = df['revenue'] - df['cost']

    summary = (
        df.groupby(['outlet_name','sku','product_name'])
        .agg({'units_sold':'sum','revenue':'sum','cost':'sum','profit':'sum'})
        .reset_index()
        .sort_values(['outlet_name','units_sold'], ascending=[True,False])
    )
    return summary

def report_discrepancies(start_date: str, end_date: str) -> dict:
    # Cash discrepancies
    cash_sql = f"""
        SELECT c.*, o.name AS outlet_name
        FROM cash_logs c
        LEFT JOIN outlets o ON o.id = c.outlet_id
        WHERE c.log_date BETWEEN '{start_date}' AND '{end_date}'
    """
    cash = sql_df(cash_sql)
    if not cash.empty:
        cash['expected'] = (
            cash['opening_balance'] +
            cash['sales'] +
            cash['bottle_deposits_in'] -
            cash['bottle_deposits_out']
        )
        cash['variance'] = cash['closing_balance'] - cash['expected']

    # Stock discrepancies
    stock_sql = f"""
        SELECT s.*, o.name AS outlet_name
        FROM stock_logs s
        LEFT JOIN outlets o ON o.id = s.outlet_id
        WHERE s.log_date BETWEEN '{start_date}' AND '{end_date}'
    """
    stock = sql_df(stock_sql)

    sales_sql = f"""
        SELECT outlet_id, sku, SUM(units_sold) as sold
        FROM sales_logs
        WHERE log_date BETWEEN '{start_date}' AND '{end_date}'
        GROUP BY outlet_id, sku
    """
    sales = sql_df(sales_sql)

    if not stock.empty:
        merged = stock.merge(sales, on=['outlet_id','sku'], how='left').fillna({'sold':0})
        merged['expected_closing'] = (
            merged['opening_stock'] +
            merged['purchases'] +
            merged['transfers_in'] -
            merged['transfers_out'] -
            merged['sold']
        )
        merged['variance'] = merged['closing_stock'] - merged['expected_closing']
    else:
        merged = stock

    return {'cash': cash, 'stock': merged}

# -----------------------
# Streamlit UI
# -----------------------
def main():
    st.set_page_config(page_title="Bar Loss Control", layout='wide')
    st.title("🍺 Bar Loss Control System")

    init_db()

    menu = st.sidebar.selectbox("Menu", ["Home","Setup / Imports","Manual Entry","Reports","Download DB"]) 

    if menu == 'Home':
        st.markdown("""
        **Local app** — stores data in `bar_loss_control.db`.

        - Use **Setup / Imports** to add outlets, employees, and bulk import CSVs.  
        - Use **Manual Entry** to paste rows from scanned forms.  
        - Use **Reports** to generate insights.  
        """)
        st.subheader("Quick stats")
        try:
            st.metric("Products", len(sql_df('SELECT * FROM products')))
            st.metric("Outlets", len(sql_df('SELECT * FROM outlets')))
            st.metric("Employees", len(sql_df('SELECT * FROM employees')))
        except Exception:
            st.write("No data yet.")

    elif menu == 'Setup / Imports':
        st.header("Setup — add outlets, employees, products or import CSVs")
        st.subheader("Add outlet")
        with st.form('add_outlet'):
            code = st.text_input('Outlet code (unique, e.g. O1)')
            name = st.text_input('Outlet name')
            location = st.text_input('Location/address')
            if st.form_submit_button('Add outlet'):
                conn = get_conn(); cur = conn.cursor()
                cur.execute('INSERT OR IGNORE INTO outlets (code,name,location) VALUES (?,?,?)',(code,name,location))
                conn.commit(); conn.close()
                st.success('Outlet added')

        st.subheader('Add employee')
        with st.form('add_employee'):
            empcode = st.text_input('Emp code (unique, e.g. E1)')
            ename = st.text_input('Full name')
            role = st.text_input('Role', 'Bartender')
            phone = st.text_input('Phone / WhatsApp')
            if st.form_submit_button('Add employee'):
                conn = get_conn(); cur = conn.cursor()
                cur.execute('INSERT OR IGNORE INTO employees (empcode,name,role,phone) VALUES (?,?,?,?)',(empcode,ename,role,phone))
                conn.commit(); conn.close()
                st.success('Employee added')

        st.subheader('Import CSVs')
        col1, col2 = st.columns(2)
        with col1:
            prod_file = st.file_uploader('Products CSV', type=['csv','xlsx'], key='prod')
            if prod_file:
                try:
                    if prod_file.name.lower().endswith('.xlsx'):
                        dfp = pd.read_excel(prod_file)
                    else:
                        dfp = pd.read_csv(prod_file)
                    ingest_products_df(dfp)
                    st.success(f'Imported {len(dfp)} products')
                except Exception as e:
                    st.error(f'Error: {e}')
        with col2:
            emp_file = st.file_uploader('Employees CSV', type=['csv','xlsx'], key='emp')
            if emp_file:
                try:
                    if emp_file.name.lower().endswith('.xlsx'):
                        dfe = pd.read_excel(emp_file)
                    else:
                        dfe = pd.read_csv(emp_file)
                    ingest_employees_df(dfe)
                    st.success(f'Imported {len(dfe)} employees')
                except Exception as e:
                    st.error(f'Error: {e}')

    elif menu == 'Manual Entry':
        st.header('Manual Entry')
        st.markdown("Paste data from scanned paper forms.")

        outlet_code = st.text_input('Outlet code (existing)')
        handover_empcode = st.text_input('Handover Emp code')
        takeover_empcode = st.text_input('Takeover Emp code')
        log_date = st.date_input('Log date', value=date.today())
        meta = dict(outlet_code=outlet_code, handover_empcode=handover_empcode, takeover_empcode=takeover_empcode, date=log_date.isoformat())

        st.subheader('Stock entry')
        st.markdown("Columns: SKU,ProductName,OpeningStock,Purchases,TransfersIn,TransfersOut,ClosingStock,HandoverSign,TakeoverSign")
        stock_csv = st.text_area('Paste stock CSV rows here')
        if st.button('Save stock'):
            try:
                df = pd.read_csv(io.StringIO(stock_csv))
                ingest_stock_sheet(df, meta)
                st.success('Stock saved')
            except Exception as e:
                st.error(f'Error: {e}')

        st.subheader('Sales entry')
        st.markdown("Columns: SKU,ProductName,UnitsSold,CostPerUnit,SellPricePerUnit,RequiresReturnableBottle,DepositPerBottle")
        sales_csv = st.text_area('Paste sales CSV rows here')
        if st.button('Save sales'):
            try:
                df = pd.read_csv(io.StringIO(sales_csv))
                ingest_sales_sheet(df, meta)
                st.success('Sales saved')
            except Exception as e:
                st.error(f'Error: {e}')

        st.subheader('Cash entry')
        st.markdown("Columns: OpeningBalance,Sales,BottleDepositsIn,BottleDepositsOut,ClosingBalance,HandoverSign,TakeoverSign")
        cash_csv = st.text_area('Paste cash CSV rows here')
        if st.button('Save cash'):
            try:
                df = pd.read_csv(io.StringIO(cash_csv))
                ingest_cash_sheet(df, meta)
                st.success('Cash saved')
            except Exception as e:
                st.error(f'Error: {e}')

        st.subheader('Bottle entry')
        st.markdown("Columns: OpeningEmpties,EmptiesReceived,DepositCashReceived,DepositCashRefunded,ClosingEmpties,HandoverSign,TakeoverSign")
        bottles_csv = st.text_area('Paste bottle CSV rows here')
        if st.button('Save bottles'):
            try:
                df = pd.read_csv(io.StringIO(bottles_csv))
                ingest_bottles_sheet(df, meta)
                st.success('Bottle log saved')
            except Exception as e:
                st.error(f'Error: {e}')

    elif menu == 'Reports':
        st.header('Reports')
        st.markdown('Select a date range and run reports. CSV download available for each report.')

        date_range = st.date_input("Date range", value=(date.today(), date.today()))
        if not isinstance(date_range, tuple) or len(date_range) != 2:
            st.error("Please pick a valid start and end date.")
        else:
            start, end = date_range
            if start > end:
                st.error('Start must be <= end')
            else:
                if st.button('Product performance (sales, revenue, profit)'):
                    df = report_product_performance(start.isoformat(), end.isoformat())
                    if df.empty:
                        st.info('No sales data in range')
                    else:
                        st.dataframe(df)
                        st.bar_chart(df.groupby("product_name")["units_sold"].sum())
                        st.download_button('Download CSV', data=df.to_csv(index=False).encode('utf-8'),
                                           file_name='product_performance.csv', mime='text/csv')

                if st.button('Discrepancies (cash & stock)'):
                    out = report_discrepancies(start.isoformat(), end.isoformat())
                    cash, stock = out['cash'], out['stock']

                    st.subheader('Cash discrepancies')
                    if cash.empty:
                        st.info('No cash logs in range')
                    else:
                        st.dataframe(cash[['id','outlet_name','log_date','opening_balance','sales',
                                           'closing_balance','expected','variance']])
                        st.bar_chart(cash.groupby("outlet_name")["variance"].sum())
                        st.download_button('Download cash CSV',
                                           data=cash.to_csv(index=False).encode('utf-8'),
                                           file_name='cash_discrepancies.csv', mime='text/csv')

                    st.subheader('Stock discrepancies (variance = closing - expected)')
                    if stock.empty:
                        st.info('No stock logs in range')
                    else:
                        st.dataframe(stock[['id','outlet_name','log_date','sku','product_name',
                                            'opening_stock','purchases','sold','closing_stock',
                                            'expected_closing','variance']])
                        st.bar_chart(stock.groupby("product_name")["variance"].sum())
                        st.download_button('Download stock CSV',
                                           data=stock.to_csv(index=False).encode('utf-8'),
                                           file_name='stock_discrepancies.csv', mime='text/csv')

    elif menu == 'Download DB':
        if os.path.exists(DB_PATH):
            with open(DB_PATH,'rb') as f:
                st.download_button('Download SQLite DB', data=f, file_name=DB_PATH, mime='application/x-sqlite3')
        else:
            st.warning('No database file yet')

if __name__ == "__main__":
    main()

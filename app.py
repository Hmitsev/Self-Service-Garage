import os
import uuid
import hashlib
import base64
import json
import calendar
from contextlib import contextmanager
from datetime import datetime, date, timedelta
from pathlib import Path

import psycopg2
from psycopg2 import IntegrityError
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool
import streamlit as st
import time
import secrets
from pywebpush import webpush, WebPushException
from decimal import Decimal

APP_DIR = Path(__file__).parent
DATA_DIR = APP_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
PROFILE_DIR = UPLOAD_DIR / "profiles"
DOC_DIR = UPLOAD_DIR / "documents"
CLIENT_BG = APP_DIR / "Designer (25).png"
ADMIN_BG = APP_DIR / "Designer (26).png"
AUTODOC_LOGO = APP_DIR / "auto.dog.jpg"
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip().strip('"').strip("'")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip().strip('"').strip("'")
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "").strip()


for folder in (DATA_DIR, UPLOAD_DIR, PROFILE_DIR, DOC_DIR):
    folder.mkdir(parents=True, exist_ok=True)

st.set_page_config(page_title="Сервиз за самообслужване", page_icon="🔧", layout="wide")

if not DATABASE_URL:
    st.error("Липсва DATABASE_URL в Render Environment.")
    st.stop()

@st.cache_resource
def get_pool():
    return ThreadedConnectionPool(
        1, 8, dsn=DATABASE_URL, sslmode="require", connect_timeout=10,
        keepalives=1, keepalives_idle=30, keepalives_interval=10,
        keepalives_count=5, application_name="garage_manager",
    )

@contextmanager
def db():
    db_pool = get_pool()
    conn = None
    broken = False
    try:
        conn = db_pool.getconn()
        if conn.closed:
            broken = True
            raise psycopg2.InterfaceError("Получена е затворена PostgreSQL връзка.")
        yield conn
        if not conn.closed:
            conn.commit()
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        broken = True
        if conn is not None and not conn.closed:
            try: conn.rollback()
            except Exception: pass
        raise
    except Exception:
        if conn is not None and not conn.closed:
            try: conn.rollback()
            except Exception: broken = True
        raise
    finally:
        if conn is not None:
            try: db_pool.putconn(conn, close=broken or bool(conn.closed))
            except Exception:
                try: conn.close()
                except Exception: pass

def fetchone(query, params=()):
    for attempt in range(2):
        try:
            with db() as conn:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(query, params); return cur.fetchone()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if attempt == 1: raise
            st.cache_resource.clear()

def fetchall(query, params=()):
    for attempt in range(2):
        try:
            with db() as conn:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(query, params); return cur.fetchall()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if attempt == 1: raise
            st.cache_resource.clear()

def execute(query, params=(), returning=False):
    for attempt in range(2):
        try:
            with db() as conn:
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(query, params); return cur.fetchone() if returning else None
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if attempt == 1: raise
            st.cache_resource.clear()

def hash_value(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
@st.cache_resource
def init_db():
    statements = [
        """CREATE TABLE IF NOT EXISTS users (
            id BIGSERIAL PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE, email TEXT, password_hash TEXT NOT NULL,
            profile_photo TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS reservations (
            id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reservation_date DATE NOT NULL, start_time TIME NOT NULL, end_time TIME NOT NULL,
            status TEXT NOT NULL DEFAULT 'Очаква потвърждение', wants_parts BOOLEAN NOT NULL DEFAULT FALSE,
            parts_comment TEXT, vin TEXT, registration_doc TEXT, parts_status TEXT,
            admin_note TEXT, door_pin TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(reservation_date, start_time)
        )""",
        """CREATE TABLE IF NOT EXISTS technical_issues (
            id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            category TEXT NOT NULL, description TEXT NOT NULL, photo TEXT,
            status TEXT NOT NULL DEFAULT 'Ново', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""",
        """CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)""",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_offer TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_offer_file TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_offer_data BYTEA",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_offer_name TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_offer_mime TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS customer_parts_decision TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS customer_parts_comment TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS customer_parts_responded_at TIMESTAMPTZ",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS final_amount NUMERIC(12,2)",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS payment_status TEXT NOT NULL DEFAULT 'unpaid'",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS payment_method TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS test_payment BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS offer_items_json TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS selected_items_json TEXT",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS selected_items_total NUMERIC(12,2)",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS offer_sent_at TIMESTAMPTZ",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS customer_selection_at TIMESTAMPTZ",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS admin_selection_confirmed_at TIMESTAMPTZ",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ",
        "ALTER TABLE reservations ADD COLUMN IF NOT EXISTS payment_due_type TEXT",
        """CREATE TABLE IF NOT EXISTS login_sessions(
            id BIGSERIAL PRIMARY KEY, user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(), created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_garage_sessions_token ON login_sessions(token_hash,last_seen)",
        """CREATE TABLE IF NOT EXISTS expenses(
            id BIGSERIAL PRIMARY KEY, expense_date DATE NOT NULL DEFAULT CURRENT_DATE,
            category TEXT NOT NULL, amount NUMERIC(12,2) NOT NULL CHECK(amount > 0),
            description TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_reservation_day ON reservations(reservation_date, start_time)",
        "CREATE INDEX IF NOT EXISTS idx_reservation_user ON reservations(user_id)",
        """CREATE TABLE IF NOT EXISTS notifications(
            id BIGSERIAL PRIMARY KEY,
            recipient_role TEXT NOT NULL,
            user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            target_page TEXT,
            reservation_id BIGINT REFERENCES reservations(id) ON DELETE CASCADE,
            is_read BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            read_at TIMESTAMPTZ
        )""",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS recipient_role TEXT",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS user_id BIGINT REFERENCES users(id) ON DELETE CASCADE",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS title TEXT",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS message TEXT",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS target_page TEXT",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS reservation_id BIGINT REFERENCES reservations(id) ON DELETE CASCADE",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS is_read BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
        "ALTER TABLE notifications ADD COLUMN IF NOT EXISTS read_at TIMESTAMPTZ",
        "UPDATE notifications SET recipient_role=CASE WHEN user_id IS NULL THEN 'admin' ELSE 'client' END WHERE recipient_role IS NULL",
        "CREATE INDEX IF NOT EXISTS idx_notifications_client ON notifications(user_id,is_read,created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_admin ON notifications(recipient_role,is_read,created_at DESC)",
        """CREATE TABLE IF NOT EXISTS garage_push_subscriptions(
            id BIGSERIAL PRIMARY KEY,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            recipient_role TEXT NOT NULL CHECK(recipient_role IN ('admin','client')),
            user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
            user_agent TEXT,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
        "CREATE INDEX IF NOT EXISTS idx_garage_push_target ON garage_push_subscriptions(recipient_role,user_id,active)",
        """CREATE TABLE IF NOT EXISTS garage_chat_messages(
          id BIGSERIAL PRIMARY KEY,user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          sender_role TEXT NOT NULL CHECK(sender_role IN ('admin','client')),
          message TEXT NOT NULL,is_read BOOLEAN NOT NULL DEFAULT FALSE,
          created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS terms_version TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS privacy_version TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS video_notice_version TEXT",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS accepted_at TIMESTAMPTZ",
        "CREATE INDEX IF NOT EXISTS idx_garage_chat ON garage_chat_messages(user_id,id DESC)",
        "ALTER TABLE garage_chat_messages ADD COLUMN IF NOT EXISTS file_name TEXT",
        "ALTER TABLE garage_chat_messages ADD COLUMN IF NOT EXISTS file_mime TEXT",
        "ALTER TABLE garage_chat_messages ADD COLUMN IF NOT EXISTS file_data BYTEA",


        """CREATE TABLE IF NOT EXISTS garage_push_settings(
            key TEXT PRIMARY KEY, value TEXT NOT NULL)""",

    ]
    with db() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
            defaults = {
                "youtube_1": "", "youtube_2": "", "youtube_3": "",
                "help_oil": "", "help_filters": "", "help_brakes": "",
                "help_interior": "", "help_exterior": "", "help_spark_plugs": "",
                "autodoc_channel": "",
                "slot_minutes": "60", "open_hour": "09:00", "close_hour": "18:00", "reservation_fee": "20.00",
                "admin_pin_hash": hash_value(os.getenv("ADMIN_PIN", "2468")),
            }
            for key, value in defaults.items():
                cur.execute("INSERT INTO settings(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING", (key, value))
            cur.execute("INSERT INTO settings(key,value) VALUES('standard_hour_fee','15.00') ON CONFLICT(key) DO NOTHING")
            cur.execute("INSERT INTO settings(key,value) VALUES('discount_percent','20') ON CONFLICT(key) DO NOTHING")
            cur.execute("INSERT INTO settings(key,value) VALUES('garage_price_migration','1') ON CONFLICT(key) DO NOTHING RETURNING key")
            if cur.fetchone():
                cur.execute("UPDATE settings SET value='12.00' WHERE key='reservation_fee' AND value='20.00'")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS admin_created BOOLEAN NOT NULL DEFAULT FALSE")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS pin_issued_at TIMESTAMPTZ")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_payment_status TEXT NOT NULL DEFAULT 'unpaid'")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_paid_at TIMESTAMPTZ")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS parts_paid_amount NUMERIC(12,2)")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS registration_doc_data BYTEA")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS registration_doc_name TEXT")
            cur.execute("ALTER TABLE reservations ADD COLUMN IF NOT EXISTS registration_doc_mime TEXT")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_garage_pin_issued ON reservations(door_pin,pin_issued_at)")


def setting(key, fallback=""):
    row = fetchone("SELECT value FROM settings WHERE key=%s", (key,))
    return row["value"] if row else fallback

def set_setting(key, value):
    execute("INSERT INTO settings(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", (key, str(value)))

def save_upload(uploaded, folder, prefix):
    if not uploaded:
        return None
    suffix = Path(uploaded.name).suffix.lower() or ".jpg"
    target = folder / f"{prefix}_{uuid.uuid4().hex}{suffix}"
    target.write_bytes(uploaded.getbuffer())
    return str(target)
@st.cache_data
def get_bg_css(background_file):

    if not background_file.exists():
        return ""

    encoded = base64.b64encode(
        background_file.read_bytes()
    ).decode()

    return (
        "background-image:"
        "linear-gradient(rgba(15,0,0,.86),rgba(15,0,0,.90)),"
        f"url(data:image/png;base64,{encoded});"
    )


def apply_style():
    background_file = ADMIN_BG if st.session_state.get("role") == "admin" else CLIENT_BG
    bg_css = get_bg_css(background_file)
    st.markdown(f"""
    <style>
    .stApp {{{bg_css} background-size:cover;background-position:center;background-attachment:fixed;}}
    .block-container {{max-width:1250px;padding-top:1.2rem;}}
    h1,h2,h3,p,label,.stMarkdown {{color:#fff;}}
    [data-testid="stSidebar"] {{background:#170707;}}
    div[data-testid="stMetric"] {{background:rgba(255,255,255,.08);border:1px solid #7c2020;border-radius:14px;padding:12px;}}
    .hero {{padding:22px;border-radius:18px;background:linear-gradient(120deg,rgba(150,0,0,.9),rgba(20,0,0,.82));border:1px solid #e63d3d;margin-bottom:18px;}}
    .notice {{padding:12px 15px;border-left:5px solid #ffcc00;background:rgba(75,55,0,.75);border-radius:8px;color:white;}}
    .slot-free {{padding:11px;text-align:center;border-radius:10px;background:#14532d;border:1px solid #22c55e;color:white;font-weight:700;margin-bottom:6px;}}
    .slot-busy {{padding:11px;text-align:center;border-radius:10px;background:#7f1d1d;border:1px solid #ef4444;color:white;font-weight:700;margin-bottom:6px;}}
    .stButton>button {{border-radius:10px;font-weight:700;}}

      @media(max-width:700px) {{
        .block-container {{padding-left:12px!important;padding-right:12px!important;max-width:100%!important;}}
        div[data-testid="stForm"] div[data-testid="stHorizontalBlock"] {{flex-direction:column!important;gap:0!important;}}
        div[data-testid="stForm"] div[data-testid="column"] {{width:100%!important;min-width:0!important;flex:1 1 100%!important;}}
        div[data-testid="stForm"] input {{min-width:0!important;max-width:100%!important;}}
        div[data-testid="stForm"] button {{width:100%!important;min-height:48px!important;}}
        div[data-testid="stTabs"] button {{min-width:0!important;white-space:normal!important;}}
      }}
      @media(max-width:700px) {{
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-client_nav_"]) {{
          display:grid!important;grid-template-columns:minmax(0,1fr) minmax(0,1fr)!important;gap:8px!important;
        }}
        div[data-testid="stHorizontalBlock"]:has(div[class*="st-key-client_nav_"]) > div[data-testid="stColumn"] {{
          min-width:0!important;width:100%!important;flex:none!important;
        }}
      }}
      /* Client menu: compact two-column buttons */
      div[class*="st-key-client_nav_"] button {{
          width:100%!important;min-height:48px!important;padding:7px 6px!important;
          font-size:clamp(.72rem,2.8vw,.95rem)!important;line-height:1.15!important;
          white-space:normal!important;border-radius:12px!important;
          border:1px solid rgba(240,90,90,.65)!important;
          background:linear-gradient(135deg,rgba(91,13,13,.82),rgba(138,18,18,.84))!important;
          color:#fff!important;box-shadow:0 4px 12px #0004!important;
      }}
      div[class*="st-key-client_nav_"] button[kind="primary"] {{
          background:linear-gradient(135deg,rgba(6,92,48,.85),rgba(17,128,65,.9))!important;
          border-color:#43e47c!important;
      }}
      @media(max-width:700px) {{
          div[class*="st-key-client_nav_"] button {{min-height:46px!important;padding:5px 3px!important;}}
      }}
    </style>""", unsafe_allow_html=True)

def user_by_phone(phone):
    return fetchone("SELECT * FROM users WHERE phone=%s", (phone.strip(),))

def push_ready():
    return bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and VAPID_SUBJECT)


def push_private_key_valid():
    try:
        raw = base64.urlsafe_b64decode(VAPID_PRIVATE_KEY + '=' * (-len(VAPID_PRIVATE_KEY) % 4))
        return len(raw) == 32
    except Exception:
        return False


def save_push_subscription(role, user_id, subscription, user_agent=''):
    if role not in ('admin', 'client') or (role == 'client' and not user_id):
        return False
    if not isinstance(subscription, dict):
        return False
    keys = subscription.get('keys') or {}
    endpoint = subscription.get('endpoint')
    if not endpoint or not keys.get('p256dh') or not keys.get('auth'):
        return False
    execute("""INSERT INTO garage_push_subscriptions(endpoint,p256dh,auth,recipient_role,user_id,user_agent,active,updated_at)
        VALUES(%s,%s,%s,%s,%s,%s,TRUE,NOW())
        ON CONFLICT(endpoint) DO UPDATE SET p256dh=EXCLUDED.p256dh,auth=EXCLUDED.auth,
        recipient_role=EXCLUDED.recipient_role,user_id=EXCLUDED.user_id,
        user_agent=EXCLUDED.user_agent,active=TRUE,updated_at=NOW()""",
        (endpoint,keys['p256dh'],keys['auth'],role,user_id if role == 'client' else None,user_agent[:500]))
    return True


def send_push(role, title, message, user_id=None):
    if not push_ready() or not push_private_key_valid():
        return {'attempted': 0, 'sent': 0, 'errors': ['VAPID не е настроен правилно.']}
    if role == 'client' and not user_id:
        return {'attempted': 0, 'sent': 0, 'errors': ['Липсва клиент.']}
    rows = fetchall("""SELECT id,endpoint,p256dh,auth FROM garage_push_subscriptions
        WHERE active AND recipient_role=%s AND (%s='admin' OR user_id=%s)""",(role,role,user_id))
    payload = json.dumps({'title':title,'body':message,'url':'/'},ensure_ascii=False)
    sent=0; errors=[]
    for row in rows:
        try:
            webpush(subscription_info={'endpoint':row['endpoint'],
                    'keys':{'p256dh':row['p256dh'],'auth':row['auth']}},
                    data=payload,vapid_private_key=VAPID_PRIVATE_KEY,
                    vapid_claims={'sub':VAPID_SUBJECT},ttl=3600)
            sent += 1
        except WebPushException as exc:
            status=getattr(getattr(exc,'response',None),'status_code',None)
            errors.append(f'HTTP {status or "?"}: {str(exc)[:160]}')
            if status in (404,410):
                execute('UPDATE garage_push_subscriptions SET active=FALSE,updated_at=NOW() WHERE id=%s',(row['id'],))
        except Exception as exc:
            errors.append(f'{type(exc).__name__}: {str(exc)[:160]}')
    return {'attempted':len(rows),'sent':sent,'errors':errors}


def notify(recipient_role, title, message, user_id=None, target_page=None, reservation_id=None):
    execute("""INSERT INTO notifications(recipient_role,user_id,title,message,target_page,reservation_id)
               VALUES(%s,%s,%s,%s,%s,%s)""",
            (recipient_role,user_id,title,message,target_page,reservation_id))
    # A temporary push delivery problem must never undo the business action.
    try:
        send_push(recipient_role,title,message,user_id)
    except Exception:
        pass


# The browser component follows the Academy.Manager Web Push opt-in pattern.
# It registers the service worker from the Streamlit static directory.
PUSH_COMPONENT = st.components.v2.component(
    'garage_push_opt_in_v2',
    html="""<div id="push-overlay" hidden><div class="push-dialog">
      <div class="push-icon">🔔</div><h3>Известия от Self-Service Garage</h3>
      <p>Разрешете известията, за да получавате нови резервации, оферти, потвърждения и съобщения, дори когато приложението е затворено.</p>
      <button type="button" id="push-allow">🔔 Разреши известията</button>
      <button type="button" id="push-later">По-късно</button>
      <div id="push-status" aria-live="polite"></div>
    </div></div><div id="push-error" aria-live="polite"></div>""",
    css="""#push-overlay{position:fixed;inset:0;z-index:999999;background:rgba(0,0,0,.8);display:flex;align-items:center;justify-content:center;padding:14px}
    #push-overlay[hidden]{display:none!important}.push-dialog{width:min(420px,94vw);background:linear-gradient(145deg,#140606,#2d0c0c);border:1px solid #e05b5b;border-radius:20px;padding:24px;text-align:center;box-shadow:0 20px 60px #0009;color:white}
    .push-dialog h3{color:white;font-size:1.25rem}.push-dialog p{color:#f1dede;line-height:1.5}.push-icon{font-size:44px}
    .push-dialog button{width:100%;padding:12px;border-radius:11px;margin-top:10px;cursor:pointer;border:1px solid #f77;color:white;background:#9b1717;font-weight:800}
    #push-later{background:transparent;border-color:#b99;color:#ddd}#push-status,#push-error{font-size:.85rem;margin-top:9px;color:#fff}
    #push-error:empty{display:none}""",
    js="""export default function(component){
      const {parentElement,data,setStateValue,setTriggerValue}=component;
      const overlay=parentElement.querySelector('#push-overlay'),allow=parentElement.querySelector('#push-allow');
      const later=parentElement.querySelector('#push-later'),status=parentElement.querySelector('#push-status');
      const errorBox=parentElement.querySelector('#push-error');
      const keyBytes=(s)=>Uint8Array.from(atob((s+'='.repeat((4-s.length%4)%4)).replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0));
      const publish=(sub)=>{setStateValue('subscription',JSON.stringify(sub.toJSON()));setStateValue('userAgent',navigator.userAgent);setTriggerValue('saveRequest',Date.now());};
      const timeout=(promise,ms)=>Promise.race([promise,new Promise((_,reject)=>setTimeout(()=>reject(new Error('Service Worker не се активира навреме.')),ms))]);
      async function activeRegistration(){
        const reg=await navigator.serviceWorker.register('/app/static/service-worker.js',{scope:'/app/static/',updateViaCache:'none'});
        if(reg.active && reg.active.state==='activated')return reg;
        const worker=reg.installing||reg.waiting||reg.active;
        if(!worker)throw new Error('Не е намерен Service Worker. Проверете static/service-worker.js.');
        await timeout(new Promise((resolve,reject)=>{
          if(worker.state==='activated'){resolve();return;}
          const changed=()=>{if(worker.state==='activated'){worker.removeEventListener('statechange',changed);resolve();}
            else if(worker.state==='redundant'){worker.removeEventListener('statechange',changed);reject(new Error('Service Worker е невалиден.'));}};
          worker.addEventListener('statechange',changed);
        }),15000);
        return reg;
      }
      async function subscribe(){
        const reg=await activeRegistration();
        let sub=await reg.pushManager.getSubscription();
        if(sub&&sub.options&&sub.options.applicationServerKey){
          const a=Array.from(new Uint8Array(sub.options.applicationServerKey)),b=Array.from(keyBytes(data.publicKey));
          if(a.length!==b.length||a.some((v,i)=>v!==b[i])){await sub.unsubscribe();sub=null;}
        }
        if(!sub)sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:keyBytes(data.publicKey)});
        publish(sub);
      }
      async function boot(){
        if(!('serviceWorker' in navigator)||!('PushManager' in window)||!('Notification' in window))return;
        if(Notification.permission==='granted'){
          try{await subscribe();}catch(e){errorBox.textContent='⚠️ PUSH: '+(e.message||String(e));}
        }else if(Notification.permission==='default'&&!sessionStorage.getItem('garage_push_later_v2'))overlay.hidden=false;
      }
      allow.addEventListener('click',async()=>{
        allow.disabled=true;later.disabled=true;status.textContent='Активиране на известията...';
        try{
          const permission=await Notification.requestPermission();
          if(permission!=='granted')throw new Error('Известията не са разрешени от браузъра.');
          await subscribe();status.textContent='✅ Известията са активирани.';
          setTimeout(()=>{overlay.hidden=true;},900);
        }catch(e){status.textContent='⚠️ '+(e.message||String(e));allow.disabled=false;later.disabled=false;}
      });
      later.addEventListener('click',()=>{sessionStorage.setItem('garage_push_later_v2','1');overlay.hidden=true;});
      boot().catch(()=>{});
    }"""
)

def render_push_opt_in(role,user_id=None):
    if not push_ready():
        st.caption('🔔 PUSH не е конфигуриран в Render (VAPID ключове). Камбанката продължава да работи.')
        return
    if not push_private_key_valid():
        st.warning('VAPID_PRIVATE_KEY е с невалиден формат.')
        return
    identity = f'{role}_{user_id or 0}'
    key = f'garage_push_{identity}'
    result = PUSH_COMPONENT(data={'publicKey':VAPID_PUBLIC_KEY},
        default={'subscription':'','userAgent':'','saveRequest':None},key=key,
        on_subscription_change=lambda:None,on_userAgent_change=lambda:None,
        on_saveRequest_change=lambda:None,height=68)
    state=st.session_state.get(key,{}) or {}
    raw=getattr(result,'subscription','') or state.get('subscription') or ''
    ua=getattr(result,'userAgent','') or state.get('userAgent') or ''
    if raw:
        try:
            subscription=json.loads(raw)
            endpoint=subscription.get('endpoint') or ''
            if endpoint:
                existing=fetchone('SELECT id FROM garage_push_subscriptions WHERE endpoint=%s AND recipient_role=%s AND user_id IS NOT DISTINCT FROM %s AND active',
                    (endpoint,role,user_id if role=='client' else None))
                if not existing:
                    save_push_subscription(role,user_id,subscription,ua)
        except Exception:
            st.caption('Абонаментът не можа да се запази. Опитай отново.')

def notification_center(role,user_id=None):
    # Remove historical read entries without touching pending notifications.
    if role=='client':
        execute("DELETE FROM notifications WHERE recipient_role='client' AND user_id=%s AND is_read",(user_id,))
    else:
        execute("DELETE FROM notifications WHERE recipient_role='admin' AND is_read")
    if role=='client':
        rows=fetchall("SELECT * FROM notifications WHERE recipient_role='client' AND user_id=%s AND NOT is_read ORDER BY id DESC LIMIT 50",(user_id,))
    else:
        rows=fetchall("SELECT * FROM notifications WHERE recipient_role='admin' AND NOT is_read ORDER BY id DESC LIMIT 50")
    if not rows:return
    with st.popover(f"🔔 {len(rows)}"):
        st.markdown('### Нови известия')
        if st.button('✅ Прочети всички',key=f'clear_{role}_{user_id}'):
            if role=='client':execute("DELETE FROM notifications WHERE recipient_role='client' AND user_id=%s",(user_id,))
            else:execute("DELETE FROM notifications WHERE recipient_role='admin'")
            st.rerun()
        for n in rows:
            st.write(f"🔔 **{n['title']}**")
            st.write(n['message'])
            if st.button('Прочетено',key=f"n_{role}_{n['id']}"):
                if role=='client':
                    execute('DELETE FROM notifications WHERE id=%s AND recipient_role=%s AND user_id=%s',(n['id'],role,user_id))
                    if n.get('target_page'):st.session_state.client_page=n['target_page']
                else:execute('DELETE FROM notifications WHERE id=%s AND recipient_role=%s',(n['id'],role))
                st.rerun()
            st.divider()


@st.fragment(run_every='8s')
def chat_thread(uid,role):
    if role == 'client' and (st.session_state.get('role')!='client' or st.session_state.get('user_id')!=uid):
        st.error('Нямате достъп до този разговор.');return
    if role == 'admin' and st.session_state.get('role')!='admin':
        st.error('Нямате достъп до този разговор.');return
    rows=fetchall('SELECT * FROM garage_chat_messages WHERE user_id=%s ORDER BY id DESC LIMIT 100',(uid,))
    contact=fetchone('SELECT first_name,last_name FROM users WHERE id=%s',(uid,)) if role=='admin' else None
    contact_name=f"{contact['first_name']} {contact['last_name']}" if contact else 'Клиент'
    for r in reversed(rows):
        with st.chat_message('assistant' if r['sender_role']=='admin' else 'user'):
            sender='Admin' if r['sender_role']=='admin' else ('Вие' if role=='client' else contact_name)
            st.caption(f"{sender} · {r['created_at']:%d.%m.%Y %H:%M}")
            if r.get('message'):st.write(r['message'])
            if r.get('file_data'):
                content=bytes(r['file_data'])
                name=r.get('file_name') or 'attachment'
                mime=r.get('file_mime') or 'application/octet-stream'
                if mime.startswith('image/'):
                    st.image(content,caption=name,use_container_width=True)
                st.download_button('📎 Изтегли '+name,content,file_name=name,mime=mime,key=f"chat_download_{role}_{r['id']}")
    execute('UPDATE garage_chat_messages SET is_read=TRUE WHERE user_id=%s AND sender_role<>%s AND NOT is_read',(uid,role))
    with st.form(f'chat_{role}_{uid}',clear_on_submit=True):
        text=st.text_area('Ново съобщение',max_chars=2000)
        attachment=st.file_uploader('📎 Снимка или файл (до 8 MB)',type=['png','jpg','jpeg','webp','gif','pdf','txt','docx','xlsx'],key=f'chat_attach_{role}_{uid}')
        send=st.form_submit_button('📨 Изпрати',use_container_width=True)
    if send:
        if not text.strip() and not attachment:st.warning('Напишете съобщение или прикачете файл.');return
        content=attachment.getvalue() if attachment else None
        if content and len(content)>8*1024*1024:st.error('Файлът е по-голям от 8 MB.');return
        allowed={'image/png','image/jpeg','image/webp','image/gif','application/pdf','text/plain',
                 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
        mime=attachment.type if attachment else None
        if attachment and mime not in allowed:st.error('Неподдържан формат на файла.');return
        name=Path(attachment.name).name[:180] if attachment else None
        execute("INSERT INTO garage_chat_messages(user_id,sender_role,message,file_name,file_mime,file_data) VALUES(%s,%s,%s,%s,%s,%s)",(uid,role,text.strip(),name,mime,psycopg2.Binary(content) if content else None))
        if role=='client':
            notify('admin','Ново съобщение в чата','Клиент изпрати съобщение или файл.',target_page='Чат')
        else:
            notify('client','Ново съобщение от Admin','Имате нов отговор или файл в чата.',user_id=uid,target_page='Чат с администрацията')
        st.rerun()

def admin_chat():
    st.subheader('💬 Чат с клиенти')
    people=fetchall("""SELECT u.id,u.first_name,u.last_name,u.phone,
       COUNT(m.id) FILTER(WHERE m.sender_role='client' AND NOT m.is_read) unread,
       MAX(m.created_at) last_message FROM users u LEFT JOIN garage_chat_messages m ON m.user_id=u.id
       GROUP BY u.id ORDER BY unread DESC,last_message DESC NULLS LAST,u.first_name""")
    if not people:st.info('Няма регистрирани клиенти.');return
    labels={f"{'🔴 ' if u['unread'] else ''}{u['first_name']} {u['last_name']} · {u['phone']} · #{u['id']}":u for u in people}
    chosen=st.selectbox('Избери клиент',list(labels))
    chat_thread(labels[chosen]['id'],'admin')


@st.fragment(run_every='30s')
def admin_calendar():
    st.markdown('### 📅 Календар на заетостта')
    st.markdown("""<style>
    div[class*="st-key-cal_"] button {
      background:rgba(35,28,31,.38)!important;
      border:1px solid rgba(255,255,255,.24)!important;
      backdrop-filter:blur(12px) saturate(125%);
      -webkit-backdrop-filter:blur(12px) saturate(125%);
      box-shadow:inset 0 1px 0 rgba(255,255,255,.12),0 4px 12px rgba(0,0,0,.16)!important;
      color:#fff!important;border-radius:13px!important;min-height:48px!important;
    }
    div[class*="st-key-cal_"] button:hover {background:rgba(90,55,55,.53)!important;border-color:rgba(255,255,255,.48)!important;}
    @media(max-width:640px){div[class*="st-key-cal_"] button{padding:5px 2px!important;min-height:39px!important;font-size:.75rem!important;}}
    </style>""",unsafe_allow_html=True)

    today=date.today();a,b=st.columns(2)
    month=a.selectbox('Месец',range(1,13),index=today.month-1,key='cal_month')
    year=int(b.number_input('Година',2020,2100,today.year,key='cal_year'))
    first=date(year,month,1);last=date(year,month,calendar.monthrange(year,month)[1])
    rows=fetchall("""SELECT reservation_date,start_time,end_time,status FROM reservations
      WHERE reservation_date BETWEEN %s AND %s AND status NOT IN ('Отказана','Анулирана')""",(first,last))
    byday={}
    for r in rows:byday.setdefault(r['reservation_date'],[]).append(r)
    st.caption('🟢 Свободен ден · 🔴 Има потвърдена резервация · 🟠 Има чакаща резервация. Натисни ден за часовете.')
    for c,label in zip(st.columns(7),['Пн','Вт','Ср','Чт','Пт','Сб','Нд']):c.markdown(f'**{label}**')
    for week in calendar.Calendar().monthdatescalendar(year,month):
        for c,d in zip(st.columns(7),week):
            if d.month!=month:c.write(' ');continue
            r=byday.get(d,[])
            color='🟠' if any(x['status']=='Очаква потвърждение' for x in r) else '🔴' if r else '🟢'
            if c.button(f'{color} {d.day}',key=f'cal_{d}',use_container_width=True):
                st.session_state.cal_day=d.isoformat();st.rerun()
    chosen=date.fromisoformat(st.session_state.get('cal_day',first.isoformat()))
    if not first<=chosen<=last:chosen=first
    st.markdown(f'**Часове за {chosen:%d.%m.%Y}**')
    start=datetime.combine(chosen,datetime.strptime(setting('open_hour','09:00'),'%H:%M').time())
    finish=datetime.combine(chosen,datetime.strptime(setting('close_hour','18:00'),'%H:%M').time())
    step=max(30,int(setting('slot_minutes','60')))
    for i in range(48):
        end=start+timedelta(minutes=step)
        if end>finish:break
        matches=[r for r in byday.get(chosen,[]) if r['start_time']<end.time() and r['end_time']>start.time()]
        state='🟠 Очаква' if any(x['status']=='Очаква потвърждение' for x in matches) else '🔴 Зает' if matches else '🟢 Свободен'
        st.caption(f'{start:%H:%M}–{end:%H:%M} · {state}')
        start=end


def expire_stale_parts_requests():
    expired = []
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""UPDATE reservations SET parts_status='Изтекла заявка',expires_at=NULL
                WHERE wants_parts=TRUE AND parts_payment_status<>'paid' AND expires_at IS NOT NULL
                AND expires_at<NOW() AND status NOT IN ('Анулирана','Отказана','Завършена')
                AND parts_status IN ('Очаква потвърждение','Оферта изпратена','Избор от клиента','Очаква плащане')
                RETURNING id,user_id""")
            expired=cur.fetchall()
    for row in expired:
        notify('client','Изтекла заявка',f"Резервация #{row['id']} има изтекла заявка за части. Часът остава потвърден.",
            user_id=row['user_id'],target_page='Моите резервации',reservation_id=row['id'])
        notify('admin','Изтекла заявка',f"Резервация #{row['id']} има изтекла заявка за части. Часът остава потвърден.",
            target_page='Резервации',reservation_id=row['id'])

def reservation_fee():
    try:
        return max(0.0, float(setting("reservation_fee", "20.00")))
    except Exception:
        return 20.0

def day_slots(selected_date):
    expire_stale_parts_requests()
    open_dt = datetime.combine(
        selected_date,
        datetime.strptime(setting("open_hour", "09:00"), "%H:%M").time(),
    )
    close_dt = datetime.combine(
        selected_date,
        datetime.strptime(setting("close_hour", "18:00"), "%H:%M").time(),
    )
    minutes = int(setting("slot_minutes", "60"))
    rows = fetchall(
        """SELECT start_time,end_time FROM reservations
           WHERE reservation_date=%s
             AND status NOT IN ('Отказана','Анулирана')""",
        (selected_date,),
    )

    reservations = [
        (
            datetime.combine(selected_date, row["start_time"]),
            datetime.combine(selected_date, row["end_time"]),
        )
        for row in rows
    ]

    slots = []
    current = open_dt
    while current + timedelta(minutes=minutes) <= close_dt:
        slot_end = current + timedelta(minutes=minutes)
        is_busy = any(
            current < reserved_end and slot_end > reserved_start
            for reserved_start, reserved_end in reservations
        )
        slots.append({"time": current.strftime("%H:%M"), "is_busy": is_busy})
        current = slot_end
    return slots

def session_hash(token):
    return hash_value(token)

def create_login_session(role, user_id=None):
    token = secrets.token_urlsafe(32)
    execute("INSERT INTO login_sessions(user_id,role,token_hash,last_seen) VALUES(%s,%s,%s,NOW())", (user_id,role,session_hash(token)))
    st.session_state.role = role
    if user_id: st.session_state.user_id = user_id
    st.session_state.login_token = token
    st.query_params["session"] = token

def restore_login_session():
    token = st.session_state.get("login_token") or st.query_params.get("session")
    if not token: return False
    row = fetchone("SELECT * FROM login_sessions WHERE token_hash=%s AND last_seen >= NOW()-INTERVAL '30 days'", (session_hash(token),))
    if not row:
        st.query_params.pop("session",None); return False
    execute("UPDATE login_sessions SET last_seen=NOW() WHERE id=%s",(row["id"],))
    st.session_state.login_token=token; st.session_state.role=row["role"]
    if row.get("user_id"): st.session_state.user_id=row["user_id"]
    return True

def keep_session_in_url():
    token=st.session_state.get("login_token") or st.query_params.get("session")
    if token and st.query_params.get("session") != token:
        st.query_params["session"] = token

def logout():
    token=st.session_state.get("login_token") or st.query_params.get("session")
    if token: execute("DELETE FROM login_sessions WHERE token_hash=%s",(session_hash(token),))
    st.session_state.clear(); st.query_params.clear(); st.rerun()

TERMS_VERSION = "garage-terms-1.0"
PRIVACY_VERSION = "garage-privacy-1.0"
VIDEO_VERSION = "garage-video-1.0"

TERMS_TEXT = """**ОБЩИ УСЛОВИЯ ЗА ИЗПОЛЗВАНЕ НА SELF-SERVICE GARAGE**

Оператор: **Заеков сървиз ООД**.

1. **Самостоятелна работа.** Клиентът използва сервизния пост, инструментите и оборудването самостоятелно и е длъжен да спазва инструкциите за безопасност, ограниченията за използване и указанията на оператора.
2. **Рискове и безопасност.** Работата по автомобили, с подемници и инструменти може да причини сериозни наранявания. Клиентът не трябва да използва оборудване без необходимите знания или инструктаж, при неизправност, под въздействието на алкохол или упойващи вещества, или да заобикаля защитни механизми. При опасност незабавно прекратява работа и уведомява администрацията.
3. **Отговорност.** Клиентът отговаря за вредите, причинени виновно от него, включително при неспазване на инструкциите. Операторът не поема отговорност за вреди, причинени единствено от неправомерни действия на клиента, доколкото законът допуска това. Нищо в тези условия не изключва законовата отговорност на оператора за неизправно оборудване, негови действия или бездействия, телесни увреждания или други случаи, за които освобождаване от отговорност е недопустимо.
4. **Имущество.** Умишленото повреждане на инструменти, подемници, врати или друг инвентар е забранено. При доказана виновна повреда операторът може да прекрати достъпа и да поиска обезщетение за действително установените вреди по закон. Видеозаписи могат да се използват като доказателства само законосъобразно. Нормалното износване не се санкционира.
5. **Достъп.** PIN кодът е персонален за резервацията и не се предоставя на други лица. Клиентът спазва резервирания период и правилата на обекта.
6. **Видеонаблюдение.** В обозначените сервизни зони има видеонаблюдение за безопасност, защита на имуществото и установяване на инциденти. Подробностите са в отделното уведомление.
"""
PRIVACY_TEXT = """**ИНФОРМАЦИЯ ЗА ЛИЧНИТЕ ДАННИ**

Администратор на данните: **Заеков сървиз ООД**. При регистрация се обработват име, фамилия, телефон, незадължителен имейл, защитена стойност на паролата, резервации и кореспонденция, за създаване на профил, предоставяне на услугата, обслужване на заявки и изпълнение на законови задължения. Правните основания са изпълнение на договор, законово задължение и, когато е приложимо, легитимен интерес. Достъп имат само упълномощени лица и технически доставчици при подходящи гаранции. Данните се пазят само за необходимия период според целта и законовите срокове. Имате права на достъп, корекция, изтриване, ограничаване, преносимост и възражение, когато са приложими, както и право на жалба до КЗЛД (cpdp.bg).

**Преди публично пускане:** допълнете адрес, имейл за контакт, конкретни срокове за съхранение и получатели в пълната политика за поверителност.
"""
VIDEO_TEXT = """**УВЕДОМЛЕНИЕ ЗА ВИДЕОНАБЛЮДЕНИЕ**

Администратор: **Заеков сървиз ООД**. В обозначените зони на сервиза се извършва видеонаблюдение със запис за безопасност на хората, защита на оборудването и установяване на инциденти. Правно основание: легитимен интерес, след оценка на необходимостта и баланса на интересите. **Обичаен срок на съхранение: до 8 дни**, след което записите се изтриват автоматично; записи, необходими за конкретен инцидент или законово производство, могат да бъдат запазени отделно за необходимия законосъобразен срок. Достъп имат само упълномощени лица; предоставяне на компетентни органи става при законово основание. Заснетите лица имат права по GDPR, включително на информация, достъп и възражение, когато са приложими, и право на жалба до КЗЛД (cpdp.bg).

Видеонаблюдението трябва да е обозначено с информационни табели **преди влизане** в наблюдаваните зони. Настоящата отметка потвърждава информираност, а не представлява съгласие като правно основание за камерите.
"""

def register_view():
    st.subheader("Бърза регистрация")
    with st.form("register_form"):
        first = st.text_input("Име *")
        last = st.text_input("Фамилия *")
        phone = st.text_input("Телефон *")
        email = st.text_input("Имейл")
        password = st.text_input("Парола *", type="password")
        password2 = st.text_input("Повтори паролата *", type="password")
        st.markdown("### Задължителни условия")
        with st.expander("📄 Прочети Общите условия за използване на сервиза"):
            st.markdown(TERMS_TEXT)
        accept_terms = st.checkbox("Прочетох и приемам Общите условия за използване на сервиза, включително правилата за безопасност и отговорността при повреди. *")
        with st.expander("🔒 Прочети информацията за личните данни"):
            st.markdown(PRIVACY_TEXT)
        accept_privacy = st.checkbox("Запознах се с информацията за обработване на личните ми данни. *")
        with st.expander("📹 Прочети уведомлението за видеонаблюдение"):
            st.markdown(VIDEO_TEXT)
        accept_video = st.checkbox("Информиран съм за видеонаблюдението в сервиза и 8-дневния срок за съхранение на записите. *")
        submitted = st.form_submit_button("Създай профил", use_container_width=True)
    if submitted:
        if not all([first.strip(), last.strip(), phone.strip(), password]):
            st.error("Попълни всички задължителни полета.")
        elif password != password2:
            st.error("Паролите не съвпадат.")
        elif not (accept_terms and accept_privacy and accept_video):
            st.error("За регистрация трябва да потвърдите и трите задължителни условия.")
        elif user_by_phone(phone):
            st.error("Вече има профил с този телефон.")
        else:
            row = execute("""INSERT INTO users(first_name,last_name,phone,email,password_hash,profile_photo,
                terms_version,privacy_version,video_notice_version,accepted_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()) RETURNING id""",
                (first.strip(),last.strip(),phone.strip(),email.strip(),hash_value(password),None,
                 TERMS_VERSION,PRIVACY_VERSION,VIDEO_VERSION),True)
            create_login_session("client",row["id"])
            st.rerun()

def login_view():

    st.subheader("Вход")

    tab_client, tab_admin = st.tabs(
        ["Клиент", "Администратор"]
    )

    with tab_client:

        with st.form("client_login_form"):

            phone = st.text_input(
                "Телефон",
                key="login_phone"
            )

            password = st.text_input(
                "Парола",
                type="password",
                key="login_pass"
            )

            login_pressed = st.form_submit_button(
                "Вход като клиент",
                use_container_width=True,
            )

        if login_pressed:

            user = user_by_phone(phone)

            if user and user["password_hash"] == hash_value(password):

                create_login_session("client",user["id"])
                st.rerun()

            st.error("Невалиден телефон или парола.")

    with tab_admin:

        with st.form("admin_login_form"):

            pin = st.text_input(
                "Администраторски PIN",
                type="password",
            )

            admin_login_pressed = st.form_submit_button(
                "Вход в админ панела",
                use_container_width=True,
            )

        if admin_login_pressed:

            if hash_value(pin) == setting("admin_pin_hash"):

                create_login_session("admin")
                st.rerun()

            st.error("Невалиден администраторски PIN.")

def video_section():
    st.markdown(
        """
        <h2 style="
            color:#ff2f2f;
            font-weight:800;
            margin-bottom:20px;
        ">
            Запознаване със сервиза
        </h2>
        """,
        unsafe_allow_html=True,
    )

    videos = [
        {
            "title": "Как работи Приложението",
            "setting_key": "youtube_1",
            "description": "Основни правила за работа с приложението.",
    
        },
        {
            "title": "Как да използвам Сервиза",
            "setting_key": "youtube_2",
            "description": "Основни правила за работа в сервиза.",
        },
        {
            "title": "Работа с подемник и Правила за Безопастност",
            "setting_key": "youtube_3",
            "description": "Инструкции за правилна и безопасна работа с подемника.",
        },
    ]

    columns = st.columns(3)

    for column, video in zip(columns, videos):
        with column:
            st.markdown(f"### {video['title']}")

            url = setting(video["setting_key"], "").strip()

            if url:
                st.video(url)
            else:
                st.info("Видеото ще бъде добавено от администратора.")
                st.caption(video["description"])

PART_BRANDS_BRAKES = ["ABE", "ATE", "BLUE PRINT", "BOSCH", "BRECK", "BREMBO", "DBA", "DELPHI", "FEBI", "FERODO", "FTE", "HERTH+BUSS JAKOPARTS", "JURID", "LPR", "MEYLE", "TEXTAR", "TRW", "VALEO", "ОЕ (оригинален продукт)", "Друго"]
PART_BRANDS_FILTERS = ["BLUE PRINT", "BOSCH", "FEBI", "FILTRON", "HANS PRIES", "HENGST", "HERTH+BUSS JAKOPARTS", "KNECHT", "MAGNETI MARELLI", "MANN-FILTER", "PURFLUX", "PURRO", "SOFIMA", "VAICO", "ОЕ (оригинален продукт)", "Друго"]
OIL_BRANDS = ["CASTROL", "CHEMPIOIL", "CHEMPIOIL MOTO", "COMMA", "ELF", "FEBI", "FUCHS OIL", "LIQUI MOLY", "MOBIL", "MOTUL", "RAVENOL", "REVLINE", "REVLINE MOTO", "VALVOLINE", "ZF", "ОЕ (оригинален продукт)", "Друго"]
OIL_SPECS = ["0W12", "0W16", "0W20", "0W30", "0W40", "0W8", "10W", "10W30", "10W40", "10W50", "10W60", "15W30", "15W40", "15W50", "15W60", "20W20", "20W40", "20W50", "20W60", "25W40", "5W16", "5W20", "5W30", "5W40", "5W50", "75W80", "75W90", "Друга / по спецификация на автомобила"]
BATTERY_BRANDS = ["4 RIDE", "4MAX", "BOSCH", "CARTECHNIC", "EXIDE", "FURYA", "VARTA", "YUASA", "ОЕ (оригинален продукт)", "Друго"]
FLUID_TYPES = ["Спирачна течност", "Антифриз", "Течност за чистачки", "AdBlue", "Добавка", "Почистващ агент", "Зимна химия", "Проникващ спрей", "Каша за ръце", "Обезмаслител", "Лепило", "Друга химия"]


def quantity_input(key):
    return st.number_input("Брой / количество", min_value=1, max_value=50, value=1, step=1, key=key)


def parts_order_builder():
    st.markdown("### Поръчка на части")
    st.caption("Отворете желаната категория, попълнете вариантите и натиснете „Добави в поръчката“.")
    selected = []

    def add_line(title, details, qty):
        selected.append(f"{title}: {details}; количество: {int(qty)}")
        st.success(f"Добавено: {title}")

    for title, axle_key in [("Дискове", "discs"), ("Накладки", "pads")]:
        with st.expander(title):
            axle = st.selectbox("Позиция", ["Предни", "Задни", "Предни и задни"], key=f"{axle_key}_axle")
            brands = st.multiselect("Желани марки за оферта", PART_BRANDS_BRAKES, key=f"{axle_key}_brands")
            comment = st.text_input("Коментар", key=f"{axle_key}_comment")
            qty = quantity_input(f"{axle_key}_qty")
            if st.checkbox("Добави в поръчката", key=f"{axle_key}_add"):
                add_line(title, f"{axle}; марки: {', '.join(brands) or 'без предпочитание'}; {comment or 'без коментар'}", qty)

    for title, key in [("Маслен филтър", "oil_filter"), ("Горивен филтър", "fuel_filter"), ("Въздушен филтър", "air_filter"), ("Кабинен филтър", "cabin_filter")]:
        with st.expander(title):
            brands = st.multiselect("Желани марки за оферта", PART_BRANDS_FILTERS, key=f"{key}_brands")
            comment = st.text_input("Коментар", key=f"{key}_comment")
            qty = quantity_input(f"{key}_qty")
            if st.checkbox("Добави в поръчката", key=f"{key}_add"):
                add_line(title, f"марки: {', '.join(brands) or 'без предпочитание'}; {comment or 'без коментар'}", qty)

    with st.expander("Масло"):
        brands = st.multiselect("Желани марки за оферта", OIL_BRANDS, key="oil_brands")
        spec = st.selectbox("Вискозитет / спецификация", OIL_SPECS, key="oil_spec")
        pack = st.selectbox("Предпочитана разфасовка", ["1 л", "4 л", "5 л", "20 л", "Друга"], key="oil_pack")
        litres = st.number_input("Необходимо количество в литри", min_value=0.5, max_value=100.0, value=5.0, step=0.5, key="oil_litres")
        comment = st.text_area("Коментар за маслото", key="oil_comment")
        qty = quantity_input("oil_qty")
        if st.checkbox("Добави в поръчката", key="oil_add"):
            add_line("Масло", f"марки: {', '.join(brands) or 'без предпочитание'}; {spec}; разфасовка {pack}; общо {litres:g} л; {comment or 'без коментар'}", qty)

    with st.expander("Течност / автохимия"):
        fluid = st.selectbox("Вид течност", FLUID_TYPES, key="fluid_type")
        pack = st.selectbox("Разфасовка", ["до 2 л", "до 5 л"], key="fluid_pack")
        oe = st.checkbox("ОЕ (оригинален продукт)", key="fluid_oe")
        comment = st.text_input("Коментар", key="fluid_comment")
        qty = quantity_input("fluid_qty")
        if st.checkbox("Добави в поръчката", key="fluid_add"):
            add_line("Течност", f"{fluid}; {pack}; {'ОЕ' if oe else 'aftermarket'}; {comment or 'без коментар'}", qty)

    with st.expander("Акумулатор"):
        brands = st.multiselect("Желани марки за оферта", BATTERY_BRANDS, key="battery_brands")
        capacity = st.number_input("Капацитет (Ah)", min_value=20.0, max_value=250.0, value=62.0, step=1.0, key="battery_capacity")
        comment = st.text_input("Допълнителни данни / размери / стартов ток", key="battery_comment")
        qty = quantity_input("battery_qty")
        if st.checkbox("Добави в поръчката", key="battery_add"):
            add_line("Акумулатор", f"марки: {', '.join(brands) or 'без предпочитание'}; {capacity:g} Ah; {comment or 'без коментар'}", qty)

    with st.expander("Гуми"):
        brand = st.text_input("Желана марка (може няколко, разделени със запетая)", key="tyre_brand")
        size = st.text_input("Размер", placeholder="Например 225/45 R17", key="tyre_size")
        oe = st.checkbox("ОЕ / оригинално вграждане", key="tyre_oe")
        qty = quantity_input("tyre_qty")
        if st.checkbox("Добави в поръчката", key="tyre_add"):
            add_line("Гуми", f"марки: {brand or 'без предпочитание'}; размер: {size or 'неуточнен'}; {'ОЕ' if oe else 'aftermarket'}", qty)

    with st.expander("Друго"):
        details = st.text_area("Опишете частта", key="other_part_details")
        oe = st.checkbox("ОЕ (оригинален продукт)", key="other_part_oe")
        qty = quantity_input("other_part_qty")
        if st.checkbox("Добави в поръчката", key="other_part_add"):
            add_line("Друго", f"{details or 'без описание'}; {'ОЕ' if oe else 'aftermarket'}", qty)
    return selected


def show_autodoc_logo(width=260):
    if AUTODOC_LOGO.exists():
        st.image(str(AUTODOC_LOGO), width=width)
    else:
        st.markdown("### AUTODOC")

def autodoc_help():
    show_autodoc_logo(750)
    st.caption("Изберете категория")
    categories = [
        ("Смяна на масло", "help_oil"), ("Смяна на филтри", "help_filters"),
        ("Смяна на дискове и накладки", "help_brakes"), ("Ремонт по интериор", "help_interior"),
        ("Ремонт по екстериор / купе", "help_exterior"), ("Смяна на свещи", "help_spark_plugs"),
    ]
    choice = st.radio("Категория", [x[0] for x in categories], horizontal=True)
    key = dict(categories)[choice]
    url = setting(key, "").strip()
    if url: st.video(url)
    else: st.info("За тази категория все още няма добавено видео.")
    channel=setting('autodoc_channel','').strip()
    if channel:st.link_button('▶️ AUTODOC видео канал',channel,use_container_width=True)

def new_reservation(user_id):
    st.subheader("Визуален календар за резервации")
    selected = st.date_input("Избери дата", min_value=date.today(), value=date.today() + timedelta(days=1))
    slots = day_slots(selected)
    slot_minutes = int(setting("slot_minutes", "60"))
    if st.session_state.get("slot_day") != selected.isoformat():
        st.session_state.slot_day = selected.isoformat()
        st.session_state.slot_start_index = None
        st.session_state.slot_end_index = None
        st.session_state.pop("pending_slot", None)
    a = st.session_state.get("slot_start_index")
    b = st.session_state.get("slot_end_index")
    selected_indexes = set(range(a, b + 1)) if a is not None and b is not None else set()
    dynamic_css = ["<style>"]
    for i, slot in enumerate(slots):
        if not slot["is_busy"]:
            dynamic_css.append(f'.st-key-res_slot_{i} button {{background:#14532d !important;border-color:#22c55e !important;color:white !important;min-height:78px !important;}}')
    for i in selected_indexes:
        dynamic_css.append(f'.st-key-res_slot_{i} button {{background:#d97706 !important;border-color:#fbbf24 !important;color:white !important;box-shadow:0 0 18px rgba(245,158,11,.55) !important;}}')
    dynamic_css.append("</style>")
    st.markdown("".join(dynamic_css), unsafe_allow_html=True)
    st.caption("🟢 Свободен • 🟠 Избран период • 🔴 Зает. Натиснете първия свободен час, после последния час от периода.")
    for row_start in range(0, len(slots), 4):
        for i, (col, slot) in enumerate(zip(st.columns(4), slots[row_start:row_start + 4]), start=row_start):
            start_time = slot["time"]
            end_time = (datetime.strptime(start_time, "%H:%M") + timedelta(minutes=slot_minutes)).strftime("%H:%M")
            if slot["is_busy"]:
                col.markdown(f'<div class="slot-busy">{start_time}–{end_time}<br>ЗАЕТ</div>', unsafe_allow_html=True)
            else:
                label = f"{start_time}–{end_time}\n{'ИЗБРАН' if i in selected_indexes else 'СВОБОДЕН'}"
                if col.button(label, key=f"res_slot_{i}", use_container_width=True):
                    if a is None or (a is not None and b is not None and a != b):
                        st.session_state.slot_start_index = i
                        st.session_state.slot_end_index = i
                    else:
                        lo, hi = sorted((a, i))
                        if any(slots[x]["is_busy"] for x in range(lo, hi + 1)):
                            st.error("Периодът преминава през зает час. Изберете друг краен час.")
                        else:
                            st.session_state.slot_start_index = lo
                            st.session_state.slot_end_index = hi
                    st.session_state.pop("pending_slot", None)
                    st.rerun()
    a = st.session_state.get("slot_start_index")
    b = st.session_state.get("slot_end_index")
    if a is None or b is None:
        st.info("Изберете свободен час. За по-дълга резервация натиснете и последния желан часови блок.")
        return
    start_value = slots[a]["time"]
    end_dt = datetime.combine(selected, datetime.strptime(slots[b]["time"], "%H:%M").time()) + timedelta(minutes=slot_minutes)
    end_value = end_dt.strftime("%H:%M")
    duration_slots = b - a + 1
    st.success(f"Избран период: {selected.isoformat()} от {start_value} до {end_value} ({duration_slots * slot_minutes // 60:g} ч.)")
    if st.button("Продължи към потвърждение", type="primary", use_container_width=True):
        st.session_state.pending_slot = (selected.isoformat(), start_value, end_value, duration_slots)
    if "pending_slot" not in st.session_state: return
    day_value, pending_start, pending_end, pending_duration = st.session_state.pending_slot
    booking_fee=reservation_fee()*max(1,pending_duration)
    st.markdown(f'### Потвърждение: {day_value}, {pending_start}–{pending_end}')
    st.caption(f'{pending_duration} × {reservation_fee():.2f} € = {booking_fee:.2f} €')
    st.warning('Плащането с карта все още е тестово. Не се извършва реална транзакция.')
    if st.button('✅ Потвърди резервацията',type='primary',use_container_width=True,key='client_confirm_booking'):
        day=date.fromisoformat(day_value)
        begin=datetime.strptime(pending_start,'%H:%M').time()
        finish=datetime.strptime(pending_end,'%H:%M').time()
        with db() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute('SELECT pg_advisory_xact_lock(%s)',(int(day.strftime('%Y%m%d')),))
                cur.execute("""SELECT id FROM reservations WHERE reservation_date=%s
                    AND status NOT IN ('Отказана','Анулирана') AND start_time<%s AND end_time>%s LIMIT 1""",(day,finish,begin))
                if cur.fetchone():
                    st.error('Избраният период вече е зает. Изберете друг час.');return
                pin=generate_door_pin(cur)
                cur.execute("""INSERT INTO reservations(user_id,reservation_date,start_time,end_time,
                    wants_parts,parts_status,door_pin,pin_issued_at,final_amount,payment_status,
                    payment_method,paid_at,test_payment,payment_due_type,status)
                    VALUES(%s,%s,%s,%s,FALSE,NULL,%s,NOW(),%s,'paid','card',NOW(),TRUE,'reservation','Потвърдена') RETURNING id""",
                    (user_id,day,begin,finish,pin,booking_fee))
                rid=cur.fetchone()['id']
        notify('admin','Нова резервация',f'Резервация #{rid} за {day:%d.%m.%Y}, {pending_start}–{pending_end}. PIN: {pin}',target_page='Резервации',reservation_id=rid)
        notify('client','🔑 PIN за сервиза',f'Вашият PIN е {pin}. Резервация #{rid}: {day:%d.%m.%Y}, {pending_start}–{pending_end}. Кодът трябва да бъде активиран от администратора в електронната брава.',user_id=user_id,target_page='Моите резервации',reservation_id=rid)
        for key in ['pending_slot','slot_start_index','slot_end_index']:st.session_state.pop(key,None)
        st.session_state.client_flash=f'Резервация #{rid} е потвърдена. Вашият PIN за вратата е {pin}. Администраторът ще го активира в системата на бравата.'
        st.rerun()


def generate_door_pin(cur):
    # Random 4-digit codes, not reused for 60 days, including concurrently booked slots.
    cur.execute("SELECT door_pin FROM reservations WHERE pin_issued_at>=NOW()-INTERVAL '60 days' AND door_pin IS NOT NULL")
    used={str(row['door_pin']) for row in cur.fetchall()}
    available=[str(i) for i in range(1000,10000) if str(i) not in used]
    if not available:raise RuntimeError('Няма свободни PIN кодове в 60-дневния период.')
    return secrets.choice(available)


def client_parts_request(user_id):
    st.subheader('🧰 Заяви части')
    mode=st.radio('Раздел', ['Нова заявка','Оферти за части'],horizontal=True,key='parts_view_mode')
    if mode=='Оферти за части':
        history(user_id,parts_only=True)
        return
    st.markdown('### Нова заявка за части')
    rows=fetchall("""SELECT id,reservation_date,start_time,end_time,wants_parts,parts_status,status
        FROM reservations WHERE user_id=%s AND status IN ('Очаква потвърждение','Потвърдена') AND (reservation_date>CURRENT_DATE OR (reservation_date=CURRENT_DATE AND end_time>CURRENT_TIME))
        ORDER BY reservation_date,start_time""",(user_id,))
    if not rows:st.info('Първо запазете час от календара.');return
    options={f"#{r['id']} · {r['reservation_date']:%d.%m.%Y} · {r['start_time']:%H:%M}–{r['end_time']:%H:%M}":r for r in rows}
    chosen=st.selectbox('Изберете датата и часа на вашата резервация',list(options),key='parts_for_booking')
    r=options[chosen]
    if r['wants_parts']:
        st.info(f"Вече има заявка за части към тази резервация. Статус: {r.get('parts_status') or 'Очаква потвърждение'}")
        st.caption('Офертата и следващите действия се обработват в „Моите резервации“.')
        return
    if datetime.combine(r['reservation_date'],r['start_time'])<datetime.now()+timedelta(days=1):
        st.warning('Заявка за части се подава минимум 1 ден преди резервацията.');return
    parts=parts_order_builder()
    vin=st.text_input('VIN (17 символа)',max_chars=17,key='parts_vin').upper().strip()
    doc=st.file_uploader('Снимка на талон или PDF',type=['jpg','jpeg','png','pdf'],key='parts_doc')
    if st.button('📨 Изпрати заявка за части',type='primary',use_container_width=True,key='parts_submit'):
        if not parts:st.error('Изберете поне един артикул.');return
        if len(vin)!=17 and not doc:st.error('Въведете VIN или приложете талон.');return
        path=None
        doc_bytes=doc.getvalue() if doc else None
        if doc_bytes and len(doc_bytes)>8*1024*1024:
            st.error('Максималният размер на талона е 8 MB.');return
        result=execute("""UPDATE reservations SET wants_parts=TRUE,parts_comment=%s,vin=%s,
            registration_doc=%s,registration_doc_data=%s,registration_doc_name=%s,registration_doc_mime=%s,parts_status='Очаква потвърждение',expires_at=NULL
            WHERE id=%s AND user_id=%s AND wants_parts=FALSE RETURNING id""",
            ('\n'.join(parts),vin,path,doc_bytes,doc.name if doc else None,doc.type if doc else None,r['id'],user_id),True)
        if not result:st.error('Заявката вече е подадена.');return
        notify('admin','Нова заявка за части',f'Части за резервация #{r["id"]}, {r["reservation_date"]:%d.%m.%Y}.',target_page='Резервации',reservation_id=r['id'])
        st.session_state.client_flash='Заявката за части е изпратена. Резервацията остава потвърдена.'
        st.rerun()

def history(user_id, parts_only=False):
    expire_stale_parts_requests()
    st.subheader("Оферти за части" if parts_only else "Моите резервации")
    rows=fetchall("""SELECT r.*, GREATEST(1, CEIL(EXTRACT(EPOCH FROM (r.end_time-r.start_time))/3600.0)) * %s AS duration_fee FROM reservations r WHERE user_id=%s ORDER BY reservation_date DESC,start_time DESC""",(reservation_fee(),user_id))
    if parts_only:
        rows=[r for r in rows if r.get('wants_parts')]
    if not rows: st.info("Няма заявки за части." if parts_only else "Все още няма резервации."); return
    for r in rows:
        day=r["reservation_date"].isoformat(); start_hour=r["start_time"].strftime("%H:%M"); end_hour=r["end_time"].strftime("%H:%M")
        display_status = (r.get("parts_status") or "Очаква потвърждение") if parts_only else r["status"]
        status_icon = ("🟠" if display_status=="Очаква потвърждение" else "🔵" if display_status=="Оферта изпратена" else "🟡" if display_status=="Очаква плащане" else "🟢" if display_status in ("Потвърдена", "Закупени") else "⚪")
        with st.expander(f"{status_icon} {day} • {start_hour}–{end_hour} • {display_status}"):
            if not parts_only:
                st.write(f"**Статус резервация:** {r['status']}")
                st.write(f"**Плащане за часа:** {'Free' if r.get('payment_method')=='free' else 'По банка' if r.get('payment_method')=='bank' else 'Тестово платено' if r.get('payment_status')=='paid' else 'Очаква плащане'}")
                if r.get('wants_parts'):st.caption('🧰 Офертите и плащането за части са в „Заяви части“ → „Оферти за части“.')
            else:
                if r.get("parts_status")=="Изтекла заявка":
                    st.warning("Заявката за части е изтекла. Резервацията на сервизния пост остава активна.")
                st.write("**Заявка за части:**","Да" if r["wants_parts"] else "Не")
                if display_status=="Очаква потвърждение":
                    st.warning("🟠 Заявката е изпратена до администрацията. Очаквайте преглед и оферта за частите. Ще получите известие, когато офертата е готова.")
                elif display_status=="Оферта изпратена":
                    st.info("🔵 Получена е оферта. Прегледайте артикулите по-долу, изберете желаните части и потвърдете, за да преминете към плащане.")
                elif display_status=="Очаква плащане":
                    st.warning("🟡 Изборът е потвърден. Следва тестово плащане по-долу.")
                elif display_status=="Закупени":
                    st.success("🟢 Плащането е отчетено. Администрацията може да поръча избраните части.")
                if r.get("parts_status"): st.write("**Статус части:**",r["parts_status"])
                if r.get("expires_at") and r.get("payment_status") != "paid" and r.get("parts_status") in ["Очаква потвърждение","Оферта изпратена","Избор от клиента","Очаква плащане"]:
                    st.warning(f"Срок за действие: {r['expires_at']:%d.%m.%Y %H:%M}. След този час резервацията се освобождава автоматично.")
                offer_bytes=bytes(r["parts_offer_data"]) if r.get("parts_offer_data") else None
                if offer_bytes:
                    with st.expander("📎 Преглед на офертата",expanded=False):
                        mime=r.get("parts_offer_mime") or "application/octet-stream"; name=r.get("parts_offer_name") or "oferta.pdf"
                        if mime.startswith("image/"): st.image(offer_bytes,caption=name,width=760)
                        elif mime=="application/pdf":
                            b64=base64.b64encode(offer_bytes).decode("utf-8")
                            pdf_data=f"data:application/pdf;base64,{b64}"
                            st.markdown(f"""<object data="{pdf_data}" type="application/pdf" width="100%" height="430" style="border:1px solid #555;border-radius:10px;">
                            <embed src="{pdf_data}" type="application/pdf" width="100%" height="430" />
                            <p style="color:white">Мобилният браузър не поддържа вграден PDF преглед. Използвайте бутона под него.</p>
                            </object>""",unsafe_allow_html=True)
                        st.download_button("📱 Отвори / изтегли офертата",offer_bytes,name,mime,key=f"offer_download_{r['id']}",use_container_width=True,type="primary")
                try: offer_items=json.loads(r.get("offer_items_json") or "[]")
                except Exception: offer_items=[]
                try: selected_items=json.loads(r.get("selected_items_json") or "[]")
                except Exception: selected_items=[]
                if r["wants_parts"] and r.get("parts_status")=="Очаква потвърждение":
                    st.info("Заявката е получена. Администрацията подготвя оферта. На този етап не се дължи плащане.")
                elif r["wants_parts"] and r.get("parts_status")=="Оферта изпратена" and offer_items:
                    st.success("🔔 Имате нова оферта. Маркирайте желаните артикули и изпратете избора за потвърждение.")
                    chosen=[]
                    for i,item in enumerate(offer_items):
                        qty=int(item.get("qty",1)); price=float(item.get("price",0)); article=str(item.get("article", "")); total=qty*price
                        if st.checkbox(f"{article} · {qty} бр. × {price:.2f} € = {total:.2f} €",key=f"choose_{r['id']}_{i}"):
                            chosen.append({"article":article,"qty":qty,"price":price,"total":total})
                    no_parts=st.checkbox("Не желая нито един артикул от офертата",key=f"no_parts_{r['id']}")
                    total=sum(x["total"] for x in chosen)
                    st.markdown(f"### Общо от избора: {total:.2f} €")
                    comment=st.text_area("Коментар към избора",key=f"comment_{r['id']}")
                    if st.button("Изпрати избора към администрацията",key=f"submit_choice_{r['id']}",use_container_width=True,type="primary"):
                        if not chosen and not no_parts: st.error("Маркирайте артикул или изберете, че не желаете части.")
                        elif chosen and no_parts: st.error("Изберете артикули или отказ от всички части, но не и двете.")
                        else:
                            if no_parts:
                                execute("""UPDATE reservations SET selected_items_json='[]',selected_items_total=0,customer_parts_decision='Отказвам частите',customer_parts_comment=%s,customer_selection_at=NOW(),customer_parts_responded_at=NOW(),parts_status='Без избрани части',payment_due_type='reservation',expires_at=NULL WHERE id=%s AND user_id=%s""",(comment.strip() or None,r["id"],user_id))
                                notify("admin","Клиентът отказа частите",f"Резервация #{r['id']}: клиентът не желае артикули от офертата.",target_page="Резервации",reservation_id=r["id"]); st.session_state.client_flash="Отказахте частите. Вече можете да платите само заявения час."
                            else:
                                execute("""UPDATE reservations SET selected_items_json=%s,selected_items_total=%s,customer_parts_decision='Изпратен избор',customer_parts_comment=%s,customer_selection_at=NOW(),customer_parts_responded_at=NOW(),parts_status='Очаква плащане',parts_paid_amount=%s,expires_at=NOW()+INTERVAL '3 hours' WHERE id=%s AND user_id=%s""",(json.dumps(chosen,ensure_ascii=False),total,comment.strip() or None,total,r["id"],user_id))
                                notify("admin","Нов избор на клиент",f"Клиентът изпрати избор по оферта за резервация #{r['id']}.",target_page="Резервации",reservation_id=r["id"]); st.session_state.client_flash="Изборът е потвърден. Продължете към тестово плащане в „Оферти за части“."
                            st.rerun()
                elif r.get("parts_status")=="Избор от клиента":
                    st.warning("Изборът е изпратен и очаква потвърждение от администрацията. Плащане още не се изисква.")
                elif r.get("parts_status")=="Очаква плащане":
                    st.success("🔔 Администрацията потвърди избраните артикули. Офертата за части е готова за отделно плащане.")
                    for x in selected_items: st.write(f"• {x.get('article')} · {x.get('qty')} бр. × {float(x.get('price',0)):.2f} €")
                    st.write(f"**Части:** {float(r.get('selected_items_total') or 0):.2f} €")
                
                elif r.get("parts_status")=="Без избрани части":
                    st.info("Не са избрани части. Резервацията остава непроменена.")
                if r.get('parts_status')=='Очаква плащане':
                    can_pay = r.get("parts_status")=="Очаква плащане"
                    if can_pay:
                        amount=float(r.get("selected_items_total") or 0)
                        st.markdown(f"### Сума за плащане: {amount:.2f} €")
                        st.warning("Тестов режим: плащането се отчита като получено, без реална картова транзакция.")
                        if st.button("💳 Плати с карта",key=f"pay_{r['id']}",use_container_width=True,type="primary"):
                            execute("""UPDATE reservations SET parts_payment_status='paid',parts_paid_at=NOW(),parts_paid_amount=%s,parts_status='Закупени',expires_at=NULL WHERE id=%s AND user_id=%s""",(amount,r["id"],user_id))
                            notify("admin","Получено плащане",f"Резервация #{r['id']}: отчетено е тестово плащане {amount:.2f} €.",target_page="Финанси",reservation_id=r["id"]); st.session_state.client_flash=f"Тестовото плащане от {amount:.2f} € е отчетено. Заявката за части е платена."
                            st.rerun()
                if r.get('parts_payment_status')=='paid':st.success(f"✅ Частите са платени: {float(r.get('parts_paid_amount') or 0):.2f} €")
            if r.get("admin_note"): st.write("**Съобщение от сервиза:**",r["admin_note"])
            if r.get("door_pin"): st.success(f"PIN за вход: {r['door_pin']}")

def technical_issue(user_id):

    st.subheader("Технически проблем")

    category = st.selectbox(
        "Категория",
        [
            "Подемник",
            "Инструменти",
            "Врата / smart lock",
            "Осветление",
            "Друго",
        ],
        key="issue_category",
    )

    description = st.text_area(
        "Опиши проблема *",
        key="issue_description",
    )

    add_photo = st.checkbox(
        "📷 Добави снимка към сигнала",
        key="issue_add_photo",
    )

    photo = None

    if add_photo:
        photo_source = st.radio(
            "Как желаете да добавите снимката?",
            ["Снимай с камера", "Качи готова снимка"],
            horizontal=True,
            key="issue_photo_source",
        )

        if photo_source == "Снимай с камера":
            photo = st.camera_input(
                "Снимай проблема",
                key="issue_camera",
            )
        else:
            photo = st.file_uploader(
                "Качи снимка на проблема",
                type=["jpg", "jpeg", "png", "webp"],
                key="issue_upload",
            )
        if photo is not None:
            st.success("Снимката е добавена успешно.")

            st.image(
                photo,
                caption="Преглед на снимката преди изпращане",
                use_container_width=True,
            )

    if st.button(
        "Изпрати сигнал",
        key="submit_issue",
        use_container_width=True,
        type="primary",
    ):

        if not description.strip():
            st.error("Добави описание на проблема.")
            return

        photo_path = None

        if add_photo and photo is None:
            st.error(
                "Маркирали сте добавяне на снимка, "
                "но няма заснета или качена снимка."
            )
            return

        if photo is not None:
            photo_path = save_upload(
                photo,
                DOC_DIR,
                "issue",
            )

        execute(
            """
            INSERT INTO technical_issues(
                user_id,
                category,
                description,
                photo
            )
            VALUES(%s,%s,%s,%s)
            """,
            (
                user_id,
                category,
                description.strip(),
                photo_path,
            ),
        )

        notify("admin","Нов технически сигнал",f"Нов технически сигнал: {category}.",target_page="Технически сигнали"); st.session_state.client_flash = (
            "Техническият сигнал е изпратен успешно."
        )

        for key in [
            "issue_description",
            "issue_add_photo",
            "issue_photo_source",
            "issue_camera",
            "issue_upload",
        ]:
            st.session_state.pop(key, None)

        st.rerun()


def client_panel():
    user = fetchone("SELECT * FROM users WHERE id=%s", (st.session_state.user_id,))

    if "client_page" not in st.session_state:
        st.session_state.client_page = "Начало"

    st.markdown('<div class="hero">', unsafe_allow_html=True)
    c1, c2, c3 = st.columns([1, 2, 1])
    with c2:
        st.image(APP_DIR / "Designer (27).jpg")
    st.markdown(
        f"<p style='text-align:center;color:white;'>Здравей, {user['first_name']}.</p>",
        unsafe_allow_html=True,
    )
    st.markdown("</div>", unsafe_allow_html=True)

    nav_items = [
        ("🏠 Начало", "Начало"),
        ("🎬 AUTODOC видеа", "Помощ от AUTODOC"),
        ("📅 Запази час", "Запази час"),
        ("🧰 Заяви части", "Заяви части"),
        ("🧾 Моите резервации", "Моите резервации"),
        ("🛠 Технически проблем", "Технически проблем"),
        ("💬 Чат с администрация", "Чат с администрацията"),
    ]
    # Two rows of three buttons remain usable on a phone.
    for start in range(0,len(nav_items),2):
        nav_columns=st.columns(2)
        for column,(label,page_name) in zip(nav_columns,nav_items[start:start+2]):
            with column:
                if st.button(
                    label,
                    key="client_nav_autodoc" if page_name == "Помощ от AUTODOC" else f"client_nav_{page_name}",
                    use_container_width=True,
                    type="primary" if st.session_state.client_page == page_name else "secondary",
                ):
                    st.session_state.client_page = page_name
                    st.rerun()
    with st.sidebar:
        st.write(f"**{user['first_name']} {user['last_name']}**")
        if st.button("🏠 Начало", key="sidebar_home", use_container_width=True):
            st.session_state.client_page = "Начало"
            st.rerun()
        if st.button("👤 Моят профил", key="sidebar_profile", use_container_width=True):
            st.session_state.client_page = "Моят профил"
            st.rerun()
        if st.button("Изход", use_container_width=True):
            logout()

    if st.session_state.get("client_flash"):
        st.success(st.session_state.pop("client_flash"))

    client_unread=fetchone("SELECT COUNT(*) c FROM garage_chat_messages WHERE user_id=%s AND sender_role='admin' AND NOT is_read",(user['id'],))['c']
    if client_unread:st.info(f'💬 Имате {client_unread} непрочетени съобщения от Admin.')
    # Камбанката е видима във всяка секция на клиентския профил.
    notification_center("client",user["id"])
    render_push_opt_in("client",user["id"])

    page = st.session_state.client_page
    st.markdown("---")
    if page == "Начало":
        video_section()
    elif page == "Помощ от AUTODOC":
        autodoc_help()
    elif page == "Запази час":
        new_reservation(user["id"])
    elif page == "Моите резервации":
        history(user["id"])
    elif page == "Заяви части":
        client_parts_request(user["id"])
    elif page == "Технически проблем":
        technical_issue(user["id"])
    elif page == 'Чат с администрацията':
        st.subheader('💬 Чат с администрация')
        chat_thread(user['id'],'client')
    else:
        st.subheader("Моят профил")
        st.write(f"**Име:** {user['first_name']} {user['last_name']}")
        st.write(f"**Телефон:** {user['phone']}")
        st.write(f"**Имейл:** {user['email'] or '—'}")

def admin_create_reservation():
    st.markdown('### 📌 Административна резервация')
    enabled=st.checkbox('Резервирай час от администрацията',key='admin_book_enabled')
    if not enabled:return
    people=fetchall('SELECT id,first_name,last_name,phone FROM users ORDER BY first_name,last_name')
    if not people:
        st.warning('Първо трябва да има регистриран клиент, към когото да се свърже резервацията.')
        return
    labels={f"{r['first_name']} {r['last_name']} · {r['phone']} · #{r['id']}":r['id'] for r in people}
    client_label=st.selectbox('Клиент',list(labels),key='admin_book_user')
    day=st.date_input('Дата на резервацията',min_value=date.today(),key='admin_book_date')
    slots=day_slots(day)
    if not slots:st.warning('Няма налични часове за избраната дата.');return
    step=max(30,int(setting('slot_minutes','60')))
    free=[i for i,x in enumerate(slots) if not x['is_busy']]
    if not free:st.warning('Всички часове са заети.');return
    start_idx=st.selectbox('Начален час',free,format_func=lambda i:slots[i]['time'],key='admin_book_start')
    ends=[]
    for i in range(start_idx,len(slots)):
        if slots[i]['is_busy']:break
        ends.append(i)
    end_idx=st.selectbox('Последен часови блок',ends,format_func=lambda i:slots[i]['time'],key='admin_book_end')
    count=end_idx-start_idx+1
    start_time=datetime.strptime(slots[start_idx]['time'],'%H:%M').time()
    end_time=(datetime.combine(day,datetime.strptime(slots[end_idx]['time'],'%H:%M').time())+timedelta(minutes=step)).time()
    total=round(count*reservation_fee(),2)
    st.info(f'{day:%d.%m.%Y} · {start_time:%H:%M}–{end_time:%H:%M} · {count} × {reservation_fee():.2f} € = {total:.2f} €')
    c1,c2=st.columns(2)
    free_clicked=c1.button('✅ Потвърди Free',key='admin_book_free',use_container_width=True)
    bank_clicked=c2.button('🏦 Резервация по банка',key='admin_book_bank',use_container_width=True)
    if not (free_clicked or bank_clicked):return
    # Atomic overlap guard, serialized by a transaction-scoped advisory lock for this date.
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SELECT pg_advisory_xact_lock(%s)',(int(day.strftime('%Y%m%d')),))
            cur.execute("""SELECT id FROM reservations WHERE reservation_date=%s
                AND status NOT IN ('Отказана','Анулирана') AND start_time<%s AND end_time>%s LIMIT 1""",
                (day,end_time,start_time))
            if cur.fetchone():
                st.error('Междувременно този час е зает. Изберете друг период.');return
            cur.execute("""INSERT INTO reservations(user_id,reservation_date,start_time,end_time,status,
                wants_parts,final_amount,payment_status,payment_method,paid_at,test_payment,
                payment_due_type,admin_created,admin_note)
                VALUES(%s,%s,%s,%s,'Потвърдена',FALSE,%s,'paid',%s,NOW(),FALSE,'reservation',TRUE,%s)
                RETURNING id""",(labels[client_label],day,start_time,end_time,
                  total if bank_clicked else 0,'bank' if bank_clicked else 'free',
                  'Административна резервация: платена по банка.' if bank_clicked else 'Административна безплатна резервация.'))
            rid=cur.fetchone()['id']
            pin=generate_door_pin(cur)
            cur.execute('UPDATE reservations SET door_pin=%s,pin_issued_at=NOW() WHERE id=%s',(pin,rid))
    notify('client','Нова потвърдена резервация',f'Резервация #{rid} за {day:%d.%m.%Y}, {start_time:%H:%M}–{end_time:%H:%M}. PIN: {pin}. Администраторът трябва да активира кода в бравата.',
           user_id=labels[client_label],target_page='Моите резервации',reservation_id=rid)
    st.session_state.admin_flash=f"Резервация #{rid} е записана: {'по банка' if bank_clicked else 'Free'}."
    st.rerun()

def admin_reservations():
    expire_stale_parts_requests()
    admin_calendar()
    admin_create_reservation()
    st.subheader("Мониторинг на резервациите")
    statuses=["Очаква потвърждение","Потвърдена","Отказана","Завършена"]
    selected=st.multiselect("Покажи",statuses[:2],default=statuses[:2])
    rows=fetchall("""SELECT r.*,u.first_name,u.last_name,u.phone, GREATEST(1, CEIL(EXTRACT(EPOCH FROM (r.end_time-r.start_time))/3600.0)) * %s AS duration_fee FROM reservations r JOIN users u ON u.id=r.user_id
                     WHERE r.status NOT IN ('Завършена','Отказана','Анулирана') ORDER BY r.reservation_date,r.start_time""",(reservation_fee(),))
    rows=[r for r in rows if not selected or r["status"] in selected]
    for r in rows:
        day=r["reservation_date"].isoformat(); start=r["start_time"].strftime("%H:%M"); end=r["end_time"].strftime("%H:%M")
        badge="🟠 ЧАКА ПОТВЪРЖДЕНИЕ" if r["status"]=="Очаква потвърждение" else "🟢 ПОТВЪРДЕНА"
        if r['wants_parts'] and r.get('parts_status')=='Очаква потвърждение':badge+=' · 🟠 НОВА ЗАЯВКА ЗА ЧАСТИ' 
        with st.expander(f"{badge} • #{r['id']} • {day} {start}–{end} • {r['first_name']} {r['last_name']}"):
            st.write(f"**Телефон:** {r['phone']}")
            if r['wants_parts']:
                ps=r.get('parts_status') or 'Очаква потвърждение'
                icon='🟢' if ps=='Закупени' else '🟠' if ps in ('Очаква потвърждение','Очаква плащане') else '🔵'
                st.markdown(f"### {icon} Заявка за части: {ps}")
            else:st.caption('Няма заявка за части.')
            if r["wants_parts"]:
                st.write("**VIN:**",r.get("vin") or "—"); st.write("**Заявка:**",r.get("parts_comment") or "—")
                if r.get('registration_doc_data'):
                    data=bytes(r['registration_doc_data'])
                    filename=r.get('registration_doc_name') or 'talon'
                    mime=r.get('registration_doc_mime') or 'application/octet-stream'
                    if mime.startswith('image/'):st.image(data,caption='Снимка на талона',use_container_width=True)
                    st.download_button('📎 Изтегли талона',data,file_name=filename,mime=mime,key=f"talon_db_{r['id']}")
                elif r.get('registration_doc'):
                    talon=Path(r['registration_doc'])
                    if talon.is_file():
                        data=talon.read_bytes()
                        if talon.suffix.lower() in ('.png','.jpg','.jpeg','.webp'):st.image(data,caption='Снимка на талона',use_container_width=True)
                        st.download_button('📎 Изтегли талона',data,file_name=talon.name,key=f"talon_{r['id']}")
                    else:st.warning('Талонът не е наличен на сървъра. При Render без постоянно хранилище качените файлове може да изчезнат след Deploy.')
                if r.get("expires_at"): st.warning(f"Краен срок за действие: {r['expires_at']:%d.%m.%Y %H:%M}")
            try: selected_items=json.loads(r.get("selected_items_json") or "[]")
            except Exception: selected_items=[]
            if selected_items:
                st.success("✅ ИЗБОР НА КЛИЕНТА")
                total=0
                for x in selected_items:
                    line=float(x.get("total",float(x.get("qty",1))*float(x.get("price",0)))); total+=line
                    st.write(f"• Артикул **{x.get('article')}** · {x.get('qty')} бр. × {float(x.get('price',0)):.2f} € = **{line:.2f} €**")
                st.markdown(f"### Общо избрано: {total:.2f} €")
                if r.get("customer_parts_comment"): st.write("**Коментар:**",r["customer_parts_comment"])
            elif r.get("parts_status")=="Без избрани части":
                st.info("Клиентът не е избрал части. Дължи се само таксата за часа.")
            c1,c2=st.columns(2)
            ns=c1.selectbox("Статус резервация",statuses,index=statuses.index(r["status"]),key=f"status_{r['id']}")
            c2.text_input("Статус части",value=r.get("parts_status") or "—",disabled=True,key=f"parts_state_{r['id']}")
            offer_upload=st.file_uploader("📎 Качи оферта (PDF или снимка)",type=["pdf","jpg","jpeg","png","webp"],key=f"offer_file_{r['id']}",disabled=not r["wants_parts"])
            try: existing=json.loads(r.get("offer_items_json") or "[]")
            except Exception: existing=[]
            offer_items=[]
            if r["wants_parts"] and r.get("parts_status") not in ["Избор от клиента","Очаква плащане","Без избрани части","Закупени"]:
                st.markdown("#### Артикули от офертата")
                count=st.number_input("Брой артикули",1,30,max(1,len(existing)),1,key=f"count_{r['id']}")
                for i in range(int(count)):
                    cur=existing[i] if i<len(existing) else {}; a,b,c=st.columns([2,1,1])
                    art=a.text_input("Номер артикул",value=str(cur.get("article","")),key=f"art_{r['id']}_{i}")
                    qty=b.number_input("Брой",1,999,int(cur.get("qty",1) or 1),1,key=f"qty_{r['id']}_{i}")
                    price=c.number_input("Цена/бр. (€)",0.0,100000.0,float(cur.get("price",0) or 0),0.01,key=f"price_{r['id']}_{i}")
                    if art.strip() and price>0: offer_items.append({"article":art.strip(),"qty":int(qty),"price":float(price)})
                st.markdown(f"### Общо на всички предложени артикули: {sum(x['qty']*x['price'] for x in offer_items):.2f} €")
            note=st.text_area("Съобщение към клиента",value=r.get("admin_note") or "",key=f"note_{r['id']}")
            if r.get('door_pin'):
                st.success(f"🔑 Генериран PIN: {r['door_pin']} · {day} {start}–{end}. Въведете го в приложението на електронната брава.")
            pin=st.text_input("PIN",value=r.get("door_pin") or "",key=f"pin_{r['id']}")
            if r["wants_parts"] and r.get("parts_status") in ["Очаква потвърждение","Оферта изпратена"]:
                if st.button("📨 Изпрати офертата към клиента",key=f"send_offer_{r['id']}",use_container_width=True,type="primary"):
                    if not (offer_upload or r.get("parts_offer_data")): st.error("Качете PDF или снимка с офертата.")
                    elif not offer_items: st.error("Въведете поне един артикул с номер, брой и цена.")
                    else:
                        data=r.get("parts_offer_data"); name=r.get("parts_offer_name"); mime=r.get("parts_offer_mime")
                        if offer_upload is not None: data=psycopg2.Binary(offer_upload.getvalue()); name=offer_upload.name; mime=offer_upload.type or "application/octet-stream"
                        execute("""UPDATE reservations SET parts_offer_data=%s,parts_offer_name=%s,parts_offer_mime=%s,offer_items_json=%s,parts_status='Оферта изпратена',offer_sent_at=NOW(),expires_at=NOW()+INTERVAL '3 hours',admin_note=%s WHERE id=%s""",(data,name,mime,json.dumps(offer_items,ensure_ascii=False),note.strip() or None,r["id"]))
                        notify("client","Нова оферта",f"Имате нова оферта за резервация #{r['id']}. Разполагате с 3 часа за избор.",user_id=r["user_id"],target_page="Моите резервации",reservation_id=r["id"]); st.session_state.admin_flash=f"Офертата за резервация #{r['id']} е изпратена. Клиентът има 3 часа за действие."; st.rerun()
            if r.get("parts_status")=="Избор от клиента":
                if st.button("✅ Потвърди избора на клиента",key=f"approve_choice_{r['id']}",use_container_width=True,type="primary"):
                    parts_total=float(r.get("selected_items_total") or 0)
                    total=parts_total
                    execute("""UPDATE reservations SET parts_status='Очаква плащане',admin_selection_confirmed_at=NOW(),parts_paid_amount=%s,payment_due_type='parts',expires_at=NOW()+INTERVAL '3 hours',admin_note=%s WHERE id=%s""",(total,note.strip() or None,r["id"]))
                    notify("client","Очаква плащане",f"Избраните артикули за резервация #{r['id']} са потвърдени. Вече можете да платите.",user_id=r["user_id"],target_page="Моите резервации",reservation_id=r["id"]); st.session_state.admin_flash=f"Изборът на клиента за #{r['id']} е потвърден. Изпратено е известие за плащане."; st.rerun()
            if st.button("Запази статус / PIN / съобщение",key=f"save_meta_{r['id']}",use_container_width=True):
                execute("UPDATE reservations SET status=%s,admin_note=%s,door_pin=%s WHERE id=%s",(ns,note.strip() or None,pin.strip() or None,r["id"]))
                changes=[]
                if ns != r['status']: changes.append(f"Статус: {ns}.")
                if (pin.strip() or None) != r.get('door_pin'): changes.append('PIN за достъп е обновен.')
                if (note.strip() or None) != r.get('admin_note'): changes.append('Имате ново съобщение от сервиза.')
                if changes:
                    notify('client','Обновена резервация',f"Резервация #{r['id']}: " + ' '.join(changes),
                        user_id=r['user_id'],target_page='Моите резервации',reservation_id=r['id'])
                st.session_state.admin_flash=f"Резервация #{r['id']} е обновена."; st.rerun()

def admin_archive():
    st.subheader('📁 Архив')
    a,b=st.columns(2)
    d1=a.date_input('От',date.today()-timedelta(days=3650),key='archive_from')
    d2=b.date_input('До',date.today(),key='archive_to')
    if d2<d1:st.warning('Провери датите.');return
    kind=st.radio('Тип', ['Резервации','Технически сигнали'],horizontal=True)
    if kind=='Резервации':
        flt=st.selectbox('Статус',['Всички','Завършена','Отказана','Анулирана'])
        rows=fetchall("""SELECT r.*,u.first_name,u.last_name,u.phone FROM reservations r JOIN users u ON u.id=r.user_id
          WHERE reservation_date BETWEEN %s AND %s AND status IN ('Завършена','Отказана','Анулирана')
          AND (%s='Всички' OR status=%s) ORDER BY reservation_date DESC,start_time DESC""",(d1,d2,flt,flt))
        st.metric('Резервации',len(rows))
        for r in rows:
            with st.expander(f"✅ {r['status']} · #{r['id']} · {r['reservation_date']} · {r['first_name']} {r['last_name']}",expanded=False):
                st.write(f"{r['start_time']:%H:%M}–{r['end_time']:%H:%M}")
                st.write('Телефон:',r['phone']);st.write('Статус части:',r.get('parts_status') or '—')
                st.write('Коментар:',r.get('customer_parts_comment') or '—')
    else:
        flt=st.selectbox('Категория',['Всички','Подемник','Инструменти','Врата / smart lock','Осветление','Друго'])
        rows=fetchall("""SELECT t.*,u.first_name,u.last_name FROM technical_issues t JOIN users u ON u.id=t.user_id
          WHERE t.status='Решено' AND t.created_at::date BETWEEN %s AND %s
          AND (%s='Всички' OR t.category=%s) ORDER BY t.created_at DESC""",(d1,d2,flt,flt))
        st.metric('Решени сигнали',len(rows))
        for r in rows:
            with st.expander(f"✅ #{r['id']} · {r['category']} · {r['first_name']} {r['last_name']}",expanded=False):
                st.write(r['description'])


def admin_statistics():
    st.subheader("Статистика")
    mode=st.radio('Раздел',['Резервации','Регистрирани потребители'],horizontal=True)
    if mode=='Регистрирани потребители':
        users=fetchall('SELECT first_name,last_name,email,phone,created_at FROM users ORDER BY created_at DESC')
        st.metric('Регистрирани потребители',len(users))
        q=st.text_input('🔎 Търсене по име, имейл или телефон').strip().casefold()
        filtered=[u for u in users if q in f"{u['first_name']} {u['last_name']} {u.get('email') or ''} {u['phone']}".casefold()]
        st.dataframe([{'Име':f"{u['first_name']} {u['last_name']}",'Имейл':u.get('email') or '—',
          'Телефон':u['phone'],'Регистрация':u['created_at'].strftime('%d.%m.%Y %H:%M')} for u in filtered],hide_index=True,use_container_width=True)
        return
    a,b=st.columns(2); d1=a.date_input("Период от",date.today()-timedelta(days=30),key="sf"); d2=b.date_input("Период до",date.today(),key="st")
    q=fetchone("""SELECT COUNT(*) total,COUNT(*) FILTER(WHERE status='Потвърдена') confirmed,
      COUNT(*) FILTER(WHERE status='Завършена') completed,COUNT(*) FILTER(WHERE status='Отказана') cancelled,
      COUNT(*) FILTER(WHERE wants_parts) parts,COUNT(*) FILTER(WHERE customer_parts_decision='Искам') accepted
      FROM reservations WHERE reservation_date BETWEEN %s AND %s""",(d1,d2))
    cols=st.columns(6)
    for col,label,key in zip(cols,["Общо","Потвърдени","Завършени","Отказани","С части","Приети оферти"],["total","confirmed","completed","cancelled","parts","accepted"]): col.metric(label,int(q[key] or 0))
    daily=fetchall("SELECT reservation_date,COUNT(*) total FROM reservations WHERE reservation_date BETWEEN %s AND %s GROUP BY reservation_date ORDER BY reservation_date",(d1,d2))
    if daily: st.line_chart({r["reservation_date"].isoformat():int(r["total"]) for r in daily})

def admin_finance():
    st.subheader("💰 Финанси")
    paid=float(fetchone("SELECT COALESCE(SUM(CASE WHEN payment_status='paid' THEN final_amount ELSE 0 END),0)+COALESCE(SUM(CASE WHEN parts_payment_status='paid' THEN parts_paid_amount ELSE 0 END),0) total FROM reservations")["total"] or 0)
    due=float(fetchone("SELECT COALESCE(SUM(CASE WHEN payment_status<>'paid' AND status NOT IN ('Отказана','Анулирана') THEN final_amount ELSE 0 END),0)+COALESCE(SUM(CASE WHEN parts_status='Очаква плащане' AND parts_payment_status<>'paid' THEN parts_paid_amount ELSE 0 END),0) total FROM reservations")["total"] or 0)
    spent=float(fetchone("SELECT COALESCE(SUM(amount),0) total FROM expenses")["total"] or 0)
    bank=float(fetchone("SELECT COALESCE(SUM(final_amount),0) total FROM reservations WHERE payment_status='paid' AND payment_method='bank'")['total'] or 0)
    free_count=int(fetchone("SELECT COUNT(*) c FROM reservations WHERE payment_method='free' AND admin_created=TRUE")['c'])
    st.caption(f'🏦 Платено по банка: {bank:.2f} €  |  🎁 Free резервации: {free_count}')
    c1,c2,c3,c4=st.columns(4); c1.metric("Постъпления",f"{paid:.2f} €"); c2.metric("Очаквани",f"{due:.2f} €"); c3.metric("Разходи",f"{spent:.2f} €"); c4.metric("Нетно",f"{paid-spent:.2f} €")
    with st.form("garage_expense",clear_on_submit=True):
        d=st.date_input("Дата",date.today()); cat=st.selectbox("Категория",["Инструменти","Консумативи","Ток","Вода","Други"])
        amount=st.number_input("Сума (€)",0.0,100000.0,0.0,0.01); desc=st.text_area("Описание"); save=st.form_submit_button("Добави разход",use_container_width=True)
    if save:
        if amount<=0: st.error("Сумата трябва да бъде по-голяма от 0.")
        else: execute("INSERT INTO expenses(expense_date,category,amount,description) VALUES(%s,%s,%s,%s)",(d,cat,amount,desc.strip() or None)); st.rerun()
    incomes=fetchall("""SELECT r.id,r.paid_at,r.final_amount,r.payment_due_type,r.payment_method,r.test_payment,u.first_name,u.last_name,r.reservation_date
                        FROM reservations r JOIN users u ON u.id=r.user_id WHERE r.payment_status='paid' ORDER BY r.paid_at DESC""")
    expenses=fetchall("SELECT id,expense_date,category,amount,description,created_at FROM expenses ORDER BY expense_date DESC,id DESC")
    movements=[]
    for x in incomes:
        movements.append({"Дата":x.get("paid_at") or x.get("reservation_date"),"Тип":"Free" if x.get("payment_method")=="free" else "Приход по банка" if x.get("payment_method")=="bank" else "Приход","Източник":f"Резервация #{x['id']} · {x['first_name']} {x['last_name']}","Основание":"Части + такса за час" if x.get("payment_due_type")=="parts_and_reservation" else ("Части" if x.get("payment_due_type")=="parts" else "Такса за час"),"Приход EUR":float(x.get("final_amount") or 0),"Разход EUR":0.0,"Тестово":"Да" if x.get("test_payment") else "Не"})
    part_incomes=fetchall("""SELECT r.id,r.parts_paid_at,r.parts_paid_amount,u.first_name,u.last_name
      FROM reservations r JOIN users u ON u.id=r.user_id WHERE r.parts_payment_status='paid' ORDER BY r.parts_paid_at DESC""")
    for x in part_incomes:
        movements.append({'Дата':x['parts_paid_at'],'Тип':'Приход','Източник':f"Части към резервация #{x['id']} · {x['first_name']} {x['last_name']}",
          'Основание':'Части','Приход EUR':float(x['parts_paid_amount'] or 0),'Разход EUR':0.0,'Тестово':'Да'})
    for x in expenses:
        movements.append({"Дата":x.get("created_at") or x.get("expense_date"),"Тип":"Разход","Източник":x.get("category"),"Основание":x.get("description") or "Без описание","Приход EUR":0.0,"Разход EUR":float(x.get("amount") or 0),"Тестово":"Не"})
    movements.sort(key=lambda x:str(x["Дата"]),reverse=True)
    st.markdown("### Движения")
    if movements:
        st.dataframe(movements,use_container_width=True,hide_index=True)
        try:
            from io import BytesIO
            from openpyxl import Workbook
            wb=Workbook(); ws=wb.active; ws.title="Финанси"; headers=list(movements[0].keys()); ws.append(headers)
            for m in movements: ws.append([m[h] if not isinstance(m[h],(datetime,date)) else m[h].strftime("%d.%m.%Y %H:%M") for h in headers])
            for cell in ws[1]: cell.font=cell.font.copy(bold=True)
            for col in ws.columns: ws.column_dimensions[col[0].column_letter].width=min(45,max(12,max(len(str(c.value or "")) for c in col)+2))
            bio=BytesIO(); wb.save(bio)
            st.download_button("📥 Изтегли движенията в Excel",bio.getvalue(),f"finansi_{date.today().isoformat()}.xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",use_container_width=True)
        except ImportError:
            st.error("За Excel експорта добавете openpyxl в requirements.txt.")
    else: st.info("Все още няма финансови движения.")

def admin_panel():

    st.subheader("Административен панел")

    with st.sidebar:
        page = st.radio(
            "Админ меню",
            ["Табло", "Резервации", "Архив", "Статистика", "Технически сигнали", "Видео съдържание", "Помощ AUTODOC", "Финанси", "Настройки", "Чат"],
        )
        unread=fetchone("SELECT COUNT(*) c FROM garage_chat_messages WHERE sender_role='client' AND NOT is_read")['c']
        if unread:st.warning(f'💬 {unread} непрочетени съобщения')
        st.caption("🔒 Стабилна сесия: входът се пази до 30 дни при използване")
        if st.button("Изход"):
            logout()

    if st.session_state.get("admin_flash"):
        st.success(st.session_state.pop("admin_flash"))

    # Камбанката е видима във всяка секция на Admin профила.
    notification_center("admin")
    render_push_opt_in("admin")
    if page == "Табло":
        pending = fetchone("SELECT COUNT(*) AS c FROM reservations WHERE status='Очаква потвърждение'")["c"]
        parts = fetchone("""SELECT COUNT(*) AS c FROM reservations
                          WHERE wants_parts=TRUE
                            AND status NOT IN ('Завършена','Отказана')
                            AND parts_status IN ('Очаква потвърждение','Можем да подготвим','Клиентът потвърди')""")["c"]
        issues = fetchone("SELECT COUNT(*) AS c FROM technical_issues WHERE status='Ново'")["c"]
        users = fetchone("SELECT COUNT(*) AS c FROM users")["c"]
        for col,label,value in zip(
            st.columns(4),
            ["Чакащи резервации","Заявки за части","Нови сигнали","Клиенти"],
            [pending,parts,issues,users],
        ):
            col.metric(label,value)
    elif page == "Резервации":
        admin_reservations()
    elif page == "Архив":
        admin_archive()
    elif page == 'Чат':
        admin_chat()
    elif page == "Статистика":
        admin_statistics()
    elif page == "Технически сигнали":

        rows = fetchall(
            """
            SELECT
                t.*,
                u.first_name,
                u.last_name
            FROM technical_issues t
            JOIN users u
                ON u.id = t.user_id
            WHERE t.status <> 'Решено'
            ORDER BY t.id DESC
            """
        )

        if not rows:
            st.info("Няма активни технически сигнали.")

        for r in rows:

            with st.expander(
                f"#{r['id']} • {r['category']} • "
                f"{r['first_name']} {r['last_name']} • "
                f"{r['status']}"
            ):

                st.write(r["description"])

                if r.get("photo"):

                    issue_photo_path = Path(r["photo"])

                    if issue_photo_path.exists():

                        st.markdown("**Снимка към сигнала:**")

                        suffix = issue_photo_path.suffix.lower()

                        if suffix in [
                            ".jpg",
                            ".jpeg",
                            ".png",
                            ".webp",
                        ]:
                            st.image(
                                str(issue_photo_path),
                                caption=f"Технически сигнал #{r['id']}",
                                use_container_width=True,
                            )

                            with open(
                                issue_photo_path,
                                "rb",
                            ) as issue_file:
                                st.download_button(
                                    "📥 Изтегли снимката",
                                    data=issue_file.read(),
                                    file_name=issue_photo_path.name,
                                    key=f"download_issue_{r['id']}",
                                    use_container_width=True,
                                )

                        else:
                            st.info(
                                f"Прикачен файл: "
                                f"{issue_photo_path.name}"
                            )

                    else:
                        st.warning(
                            "Към сигнала има записана снимка, "
                            "но файлът вече не е наличен на сървъра."
                        )

                else:
                    st.caption(
                        "Към този технически сигнал няма приложена снимка."
                    )

                status_options = [
                    "Ново",
                    "В работа",
                    "Решено",
                ]

                current_status = (
                    r["status"]
                    if r["status"] in status_options
                    else "Ново"
                )

                new = st.selectbox(
                    "Статус",
                    status_options,
                    index=status_options.index(current_status),
                    key=f"is_{r['id']}",
                )

                if st.button(
                    "Обнови",
                    key=f"iu_{r['id']}",
                    use_container_width=True,
                ):

                    execute(
                        """
                        UPDATE technical_issues
                        SET status=%s
                        WHERE id=%s
                        """,
                        (
                            new,
                            r["id"],
                        ),
                    )

                    if new != r['status']:
                        notify('client','Обновен технически сигнал',f"Сигнал #{r['id']}: статус {new}.",
                            user_id=r['user_id'],target_page='Технически проблем')
                    if new == "Решено":
                        st.session_state.admin_flash = (
                            f"Потвърдено: сигнал #{r['id']} "
                            "е решен и преместен в Архив."
                        )
                    else:
                        st.session_state.admin_flash = (
                            f"Потвърдено: сигнал #{r['id']} "
                            f"е със статус „{new}“."
                        )

                    st.rerun()
    elif page == "Видео съдържание":
        with st.form("videos"):
            urls = [st.text_input(f"Видео {i}", value=setting(f"youtube_{i}")) for i in range(1,4)]
            if st.form_submit_button("Запази видеата", use_container_width=True):
                for i,url in enumerate(urls,1):
                    set_setting(f"youtube_{i}",url.strip())
                st.success("Потвърдено: видеата са обновени.")
    elif page == "Финанси":
        admin_finance()
    elif page == "Помощ AUTODOC":
        st.subheader("AUTODOC помощни видеа")
        fields = [
            ("Смяна на масло", "help_oil"), ("Смяна на филтри", "help_filters"),
            ("Дискове и накладки", "help_brakes"), ("Ремонт по интериор", "help_interior"),
            ("Ремонт по екстериор / купе", "help_exterior"), ("Смяна на свещи", "help_spark_plugs"),
            ("Канал на AUTODOC", "autodoc_channel"),
        ]
        with st.form("autodoc_help_settings"):
            values = {key: st.text_input(label, value=setting(key, "")) for label, key in fields}
            if st.form_submit_button("Запази помощните линкове", use_container_width=True):
                for key, value in values.items(): set_setting(key, value.strip())
                st.success("Линковете за помощ са обновени.")
    else:
        with st.form("settings_form"):
            opening = st.text_input("Отваряне", value=setting("open_hour"))
            closing = st.text_input("Затваряне", value=setting("close_hour"))
            duration = st.number_input("Слот (минути)", 30, 240, int(setting("slot_minutes")), 30)
            st.markdown('#### 💶 Управление на цена за час')
            standard=st.number_input('Стандартна цена за час (€)',min_value=0.0,max_value=1000.0,
                value=float(setting('standard_hour_fee','15.00')),step=0.50)
            discount=st.number_input('Отстъпка (%)',min_value=0.0,max_value=100.0,
                value=float(setting('discount_percent','20')),step=1.0)
            calculated=round(standard*(1-discount/100),2)
            st.caption(f'Цена след отстъпка: {calculated:.2f} €/час')
            use_discount=st.checkbox('Прилагай изчислената цена след отстъпката при запис',value=True)
            fee = st.number_input('Активна цена за час (€)',min_value=0.0,max_value=1000.0,
                value=reservation_fee(),step=0.01,help='Тази цена се начислява на всички нови резервации.')
            new_pin = st.text_input("Нов администраторски PIN", type="password")
            if st.form_submit_button("Запази настройки"):
                datetime.strptime(opening,"%H:%M")
                datetime.strptime(closing,"%H:%M")
                set_setting("open_hour",opening)
                set_setting("close_hour",closing)
                set_setting("slot_minutes",duration)
                set_setting("standard_hour_fee",standard)
                set_setting("discount_percent",discount)
                set_setting("reservation_fee",calculated if use_discount else fee)
                if new_pin:
                    set_setting("admin_pin_hash",hash_value(new_pin))
                st.success("Потвърдено: настройките са запазени.")

try:
    init_db()
except Exception as exc:
    st.error("Неуспешна връзка с Neon. Провери DATABASE_URL в Render.")
    st.code(str(exc))
    st.stop()

if "role" not in st.session_state:
    try:
        restore_login_session()
    except Exception:
        st.cache_resource.clear()
        try: restore_login_session()
        except Exception: pass

apply_style()

if "role" not in st.session_state:

    st.markdown('<div class="hero">', unsafe_allow_html=True)

    c1, c2, c3 = st.columns([1, 2, 1])

    with c2:
        st.image(APP_DIR / "Designer (27).jpg")

    st.markdown(
        "<p style='text-align:center;color:white;font-size:18px;'>"
        "Резервация • Части • Достъп • Самообслужване"
        "</p>",
        unsafe_allow_html=True,
    )

    st.markdown("</div>", unsafe_allow_html=True)

    tab1, tab2 = st.tabs(["Създай профил", "Вход"])

    with tab1:
        register_view()

    with tab2:
        login_view()

elif st.session_state.role == "client":
    keep_session_in_url()
    client_panel()

else:
    keep_session_in_url()
    admin_panel()

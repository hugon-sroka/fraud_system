"""
=============================================================
SYNTHETIC ACCOUNT EVENTS GENERATOR
=============================================================
Cel: Generuje zdarzenia na kontach klientów (logowania, zmiany danych,
     zamówienia karty) dla tych samych 1000 kont co generate_transactions.py
     (ACC_00001 ... ACC_01000), za ostatnie 12 miesięcy.

Kanały (channel):
  ONLSVCS    - bankowość internetowa (mamy IP, brak urządzenia)
  MOBILEAPP  - aplikacja mobilna (mamy device_id i model, brak IP)
  PHN        - rozmowa z agentem (mamy informację, czy dzwoni z zarejestrowanego numeru)

Scenariusze (kolumna `scenario` to ETYKIETA do oceny reguł,
NIE używamy jej do wykrywania w modelach dbt):
  normal        - zwykła aktywność klienta
  ato_online    - przejęcie przez bankowość internetową:
                  nieudane logowania -> logowanie z obcego IP -> PHONE_ADDED
                  -> telefon z obcego numeru -> PHONE_CHANGE (OTP na nowy numer)
                  -> MAIL_ADDRESS_CHANGE -> RUSH_CARD na nowy adres
  ato_mobile    - przejęcie przez aplikację: nowe urządzenie -> EMAIL_CHANGE
                  -> telefon z obcego numeru -> RUSH_CARD
  cred_stuffing - jedno IP próbuje logować się na wiele kont; na kilku się udaje
  traveler_fp   - FAŁSZYWY ALARM: klient w podróży, loguje się ze swojego urządzenia
                  z innego kraju i zamawia RUSH_CARD na adres hotelu

Celowe problemy jakości danych (do wyłapania w staging):
  - część wartości channel/action z małej litery i ze spacjami
  - kilka RUSH_CARD bez adresu docelowego ('N/A')

Zasada domenowa: RUSH_CARD zamawia się wyłącznie przez telefon (PHN)
i NIE wymaga OTP (to nie jest zmiana danych). Najmocniejszym sygnałem
jest więc to, czy klient dzwoni z zarejestrowanego numeru
(caller_phone_match) i co działo się na koncie tuż przed zamówieniem.

Uruchomienie:
  python generate_account_events.py --output account_events.csv
  python generate_account_events.py --output account_events.csv --upload --project fraud-sytem
=============================================================
"""

import argparse
import logging
import random
import uuid
from datetime import datetime, timedelta

import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

random.seed(42)

N_ACCOUNTS = 1000
END_DATE = datetime.now().replace(microsecond=0)
START_DATE = END_DATE - timedelta(days=365)

DEVICE_MODELS = ["iPhone 13", "iPhone 14", "iPhone 15", "Galaxy S22", "Galaxy S23", "Pixel 7", "Pixel 8"]
US_STREETS = ["Main St", "Oak Ave", "Maple Dr", "Cedar Ln", "Pine St", "Elm St", "Lake Rd"]
US_CITIES = ["Minneapolis, MN", "Chicago, IL", "Denver, CO", "Seattle, WA", "Phoenix, AZ", "Boston, MA"]
FRAUD_CITIES = ["Miami, FL", "Newark, NJ", "Houston, TX", "Atlanta, GA"]
TRAVEL_HOTELS = [("ES", "Hotel Arts, Barcelona, Spain"), ("GB", "Premier Inn, London, UK"),
                 ("MX", "Hotel Riu, Cancun, Mexico"), ("JP", "Hotel Gracery, Tokyo, Japan")]
FRAUD_IPS = [("185.220.101.", "DE"), ("45.153.160.", "NL"), ("103.75.190.", "VN"), ("91.219.236.", "RU")]

COLUMNS = ["event_id", "account_id", "event_ts", "channel", "action", "otp_status",
           "caller_phone_match", "destination_address", "ip_address", "ip_country",
           "device_id", "device_model", "scenario"]

_event_counter = 0


def new_event_id() -> str:
    global _event_counter
    _event_counter += 1
    return f"EVT_{_event_counter:07d}"


def random_ts(start: datetime = START_DATE, end: datetime = END_DATE) -> datetime:
    seconds = int((end - start).total_seconds())
    return start + timedelta(seconds=random.randint(0, max(seconds, 1)))


def address(cities: list[str]) -> str:
    return f"{random.randint(10, 9999)} {random.choice(US_STREETS)}, {random.choice(cities)}"


def make_profile(i: int) -> dict:
    """Stałe cechy klienta: jego urządzenie, domowe IP, adres."""
    return {
        "account_id": f"ACC_{i:05d}",
        "device_id": f"DEV_{uuid.UUID(int=random.getrandbits(128)).hex[:8].upper()}",
        "device_model": random.choice(DEVICE_MODELS),
        "home_ip": f"73.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}",
        "home_address": address(US_CITIES),
        "uses_mobile": random.random() < 0.7,
    }


def event(acc: str, ts: datetime, channel: str, action: str, scenario: str, *,
          otp: str = "NOT_REQUIRED", caller_match=None, destination: str = "N/A",
          ip: str | None = None, ip_country: str | None = None,
          device_id: str | None = None, device_model: str | None = None) -> dict:
    return {
        "event_id": new_event_id(), "account_id": acc, "event_ts": ts,
        "channel": channel, "action": action, "otp_status": otp,
        "caller_phone_match": caller_match, "destination_address": destination,
        "ip_address": ip, "ip_country": ip_country,
        "device_id": device_id, "device_model": device_model, "scenario": scenario,
    }


def login(p: dict, ts: datetime, scenario: str = "normal", success: bool = True, **override) -> dict:
    action = "LOGIN_SUCCESS" if success else "LOGIN_FAILED"
    if override.get("channel", "MOBILEAPP" if p["uses_mobile"] and random.random() < 0.8 else "ONLSVCS") == "MOBILEAPP" \
            and "ip" not in override:
        return event(p["account_id"], ts, "MOBILEAPP", action, scenario,
                     device_id=override.get("device_id", p["device_id"]),
                     device_model=override.get("device_model", p["device_model"]))
    return event(p["account_id"], ts, "ONLSVCS", action, scenario,
                 ip=override.get("ip", p["home_ip"]), ip_country=override.get("ip_country", "US"))


# -------------------------------------------------------------
# SCENARIUSZE
# -------------------------------------------------------------

def normal_activity(p: dict) -> list[dict]:
    rows = []
    for _ in range(random.randint(40, 160)):          # ok. 1-3 logowania tygodniowo
        ts = random_ts()
        if random.random() < 0.04:                    # literówka w haśle
            rows.append(login(p, ts - timedelta(seconds=40), success=False))
        rows.append(login(p, ts))
    if random.random() < 0.05:                        # prawdziwa przeprowadzka
        ts = random_ts()
        rows.append(event(p["account_id"], ts, "PHN", "PHYSICAL_ADDRESS_CHANGE", "normal",
                          otp="VERIFIED", caller_match=True))
        rows.append(event(p["account_id"], ts + timedelta(minutes=2), "PHN", "MAIL_ADDRESS_CHANGE", "normal",
                          otp="VERIFIED", caller_match=True))
    if random.random() < 0.05:
        rows.append(event(p["account_id"], random_ts(), "ONLSVCS", "EMAIL_CHANGE", "normal",
                          otp="VERIFIED", ip=p["home_ip"], ip_country="US"))
    if random.random() < 0.02:                        # zgubiona karta, wysyłka do domu
        rows.append(event(p["account_id"], random_ts(), "PHN", "RUSH_CARD", "normal",
                          caller_match=True, destination=p["home_address"]))
    return rows


def ato_online(p: dict) -> list[dict]:
    sc = "ato_online"
    prefix, country = random.choice(FRAUD_IPS)
    ip = prefix + str(random.randint(1, 254))
    t = random_ts(START_DATE + timedelta(days=30), END_DATE - timedelta(days=2))
    rows = [login(p, t + timedelta(seconds=20 * k), sc, success=False, ip=ip, ip_country=country)
            for k in range(random.randint(3, 6))]
    t += timedelta(minutes=3)
    rows.append(login(p, t, sc, ip=ip, ip_country=country))
    rows.append(event(p["account_id"], t + timedelta(minutes=4), "ONLSVCS", "PHONE_ADDED", sc,
                      ip=ip, ip_country=country))
    t += timedelta(minutes=random.randint(20, 90))
    rows.append(event(p["account_id"], t, "PHN", "PHONE_CHANGE", sc, otp="VERIFIED", caller_match=False))
    rows.append(event(p["account_id"], t + timedelta(minutes=3), "PHN", "MAIL_ADDRESS_CHANGE", sc,
                      otp="VERIFIED", caller_match=False))
    rows.append(event(p["account_id"], t + timedelta(minutes=6), "PHN", "RUSH_CARD", sc,
                      caller_match=False, destination=address(FRAUD_CITIES)))
    return rows


def ato_mobile(p: dict) -> list[dict]:
    sc = "ato_mobile"
    dev = f"DEV_{uuid.UUID(int=random.getrandbits(128)).hex[:8].upper()}"
    model = random.choice(DEVICE_MODELS)
    t = random_ts(START_DATE + timedelta(days=30), END_DATE - timedelta(days=2))
    rows = [login(p, t, sc, channel="MOBILEAPP", device_id=dev, device_model=model)]
    rows.append(event(p["account_id"], t + timedelta(minutes=5), "MOBILEAPP", "EMAIL_CHANGE", sc,
                      otp="VERIFIED", device_id=dev, device_model=model))
    rows.append(event(p["account_id"], t + timedelta(minutes=40), "PHN", "RUSH_CARD", sc,
                      caller_match=False, destination=address(FRAUD_CITIES)))
    return rows


def traveler_fp(p: dict) -> list[dict]:
    sc = "traveler_fp"
    country, hotel = random.choice(TRAVEL_HOTELS)
    t = random_ts(START_DATE + timedelta(days=30), END_DATE - timedelta(days=10))
    rows = []
    for d in range(random.randint(4, 9)):            # logowania w trakcie podróży, SWOJE urządzenie
        rows.append(login(p, t + timedelta(days=d, hours=random.randint(0, 12)), sc,
                          channel="MOBILEAPP"))
    rows.append(event(p["account_id"], t + timedelta(days=2, hours=3), "PHN", "RUSH_CARD", sc,
                      caller_match=True, destination=hotel))
    return rows


def cred_stuffing(profiles: list[dict]) -> list[dict]:
    """Jedno IP, ~60 kont w ciągu godziny; na 3 kontach sukces i zmiana e-maila."""
    sc = "cred_stuffing"
    ip, country = "185.220.101.47", "DE"
    t = random_ts(START_DATE + timedelta(days=60), END_DATE - timedelta(days=5)).replace(hour=2, minute=11)
    victims = random.sample(profiles, 60)
    rows = []
    for k, p in enumerate(victims):
        ts = t + timedelta(seconds=k * random.randint(20, 60))
        rows.append(login(p, ts, sc, success=False, ip=ip, ip_country=country))
    for p in victims[:3]:
        ts = t + timedelta(minutes=random.randint(40, 70))
        rows.append(login(p, ts, sc, ip=ip, ip_country=country))
        rows.append(event(p["account_id"], ts + timedelta(minutes=3), "ONLSVCS", "EMAIL_CHANGE", sc,
                          ip=ip, ip_country=country))
    return rows


def add_quality_issues(df: pd.DataFrame) -> pd.DataFrame:
    """Brudne dane, które staging musi oczyścić albo oflagować."""
    dirty = df.sample(frac=0.02, random_state=1).index
    df.loc[dirty, "channel"] = " " + df.loc[dirty, "channel"].str.lower() + " "
    dirty = df.sample(frac=0.01, random_state=2).index
    df.loc[dirty, "action"] = df.loc[dirty, "action"].str.lower()
    rush = df[(df["action"] == "RUSH_CARD") & (df["scenario"] == "normal")].index[:3]
    df.loc[rush, "destination_address"] = "N/A"      # RUSH_CARD bez adresu = błędny rekord
    return df


def generate() -> pd.DataFrame:
    profiles = [make_profile(i) for i in range(1, N_ACCOUNTS + 1)]
    rows = []
    for p in profiles:
        rows += normal_activity(p)
    special = random.sample(profiles, 45)
    for p in special[:15]:
        rows += ato_online(p)
    for p in special[15:25]:
        rows += ato_mobile(p)
    for p in special[25:45]:
        rows += traveler_fp(p)
    rows += cred_stuffing(profiles)

    df = pd.DataFrame(rows, columns=COLUMNS).sort_values("event_ts").reset_index(drop=True)
    df["caller_phone_match"] = df["caller_phone_match"].astype("boolean")
    df = add_quality_issues(df)
    df["uploaded_at"] = datetime.now().replace(microsecond=0)
    return df


def upload_to_bigquery(df: pd.DataFrame, project: str, dataset: str) -> None:
    from google.cloud import bigquery

    client = bigquery.Client(project=project)
    table_ref = f"{project}.{dataset}.account_events"
    job_config = bigquery.LoadJobConfig(write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    logger.info(f"Ładuję {len(df):,} zdarzeń do {table_ref}...")
    client.load_table_from_dataframe(df, table_ref, job_config=job_config).result()
    logger.info(f"Upload zakończony: {table_ref}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fraud Detection — generator zdarzeń na kontach")
    parser.add_argument("--output", default="account_events.csv")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--project", default=None)
    parser.add_argument("--dataset", default="fraud_detection")
    args = parser.parse_args()

    df = generate()
    df.to_csv(args.output, index=False)
    logger.info(f"Zapisano {len(df):,} zdarzeń do {args.output}")
    logger.info("Zdarzenia wg scenariusza:\n" + df["scenario"].value_counts().to_string())

    if args.upload:
        if not args.project:
            parser.error("--upload wymaga --project")
        upload_to_bigquery(df, args.project, args.dataset)


if __name__ == "__main__":
    main()
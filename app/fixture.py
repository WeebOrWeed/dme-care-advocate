"""Eleanor's case and the Medicare supplier directory. Addresses only, plus coordinates used to rank distance."""

from __future__ import annotations

PATIENT = {
    "name": "Eleanor Martinez",
    "age": 72,
    "address": "4821 N Damen Ave, Apt 2B, Chicago, IL 60625",
    "lat": 41.9686,
    "lon": -87.6794,
    "coverage": "Original Medicare Part B, no Medigap",
}

EQUIPMENT = {
    "item_name": "Standard manual wheelchair",
    "code": "K0001",
}

PCP = {
    "pcp_name": "Dr. Sarah Chen",
    "practice": "Sunrise Family Medicine",
    "phone": "(312) 555-0198",
    "city": "Chicago, IL",
}

# Illustrative only. This is not the Medicare fee schedule.
ILLUSTRATIVE_APPROVED_USD = 560
ILLUSTRATIVE_OWED_USD = 112

SUPPLIERS = [
    {"name": "Lakeshore Home Medical Equipment", "phone": "(312) 555-0142", "address": "1820 N Clark St, Chicago, IL 60614", "city": "Chicago", "lat": 41.9162, "lon": -87.6371},
    {"name": "Windy City Mobility & DME", "phone": "(312) 555-0177", "address": "435 W Erie St, Chicago, IL 60654", "city": "Chicago", "lat": 41.8939, "lon": -87.6404},
    {"name": "Prairie State Medical Supply", "phone": "(773) 555-0211", "address": "3344 N Western Ave, Chicago, IL 60618", "city": "Chicago", "lat": 41.9428, "lon": -87.6886},
    {"name": "Northside CarePlus Equipment", "phone": "(773) 555-0288", "address": "5215 N Clark St, Chicago, IL 60640", "city": "Chicago", "lat": 41.9764, "lon": -87.6680},
    {"name": "ChicagoLand Durable Medical", "phone": "(312) 555-0301", "address": "900 S Wabash Ave, Chicago, IL 60605", "city": "Chicago", "lat": 41.8702, "lon": -87.6260},
    {"name": "Roosevelt Medical Supply Co", "phone": "(312) 555-0319", "address": "1147 W Roosevelt Rd, Chicago, IL 60608", "city": "Chicago", "lat": 41.8674, "lon": -87.6565},
    {"name": "Halsted Home Health Supply", "phone": "(773) 555-0356", "address": "2870 N Halsted St, Chicago, IL 60657", "city": "Chicago", "lat": 41.9336, "lon": -87.6493},
    {"name": "Midwest Mobility Solutions", "phone": "(847) 555-0402", "address": "6601 W Touhy Ave, Niles, IL 60714", "city": "Niles", "lat": 42.0118, "lon": -87.7934},
    {"name": "Belmont Medical Equipment", "phone": "(773) 555-0447", "address": "3400 W Belmont Ave, Chicago, IL 60618", "city": "Chicago", "lat": 41.9394, "lon": -87.7132},
    {"name": "Lincoln Park DME Services", "phone": "(312) 555-0468", "address": "2401 N Lincoln Ave, Chicago, IL 60614", "city": "Chicago", "lat": 41.9256, "lon": -87.6490},
    {"name": "South Loop Medical Supply", "phone": "(312) 555-0490", "address": "1530 S State St, Chicago, IL 60605", "city": "Chicago", "lat": 41.8608, "lon": -87.6272},
    {"name": "Evanston Home Medical", "phone": "(847) 555-0533", "address": "1700 Central St, Evanston, IL 60201", "city": "Evanston", "lat": 42.0489, "lon": -87.6873},
]

SCENARIOS = (
    "happy",
    "supplier_silent",
    "wrong_code",
    "order_lost",
    "patient_quiet",
    "suppliers_exhausted",
)

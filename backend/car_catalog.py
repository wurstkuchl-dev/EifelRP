"""
EifelRP — Assetto Corsa EVO 0.10 Complete Dealership Catalog & Matcher
======================================================================
Complete progression catalog covering all 77 Assetto Corsa EVO 0.10 road,
sport, super, GT, and open-wheel vehicles across 28 manufacturers and five
RPG tiers balanced around Eifel courier payouts.

Because `Local\\acevo_pmf_graphics@3086` emits up to 33 ASCII characters per
car model (and ACE 0.10 includes multiple trims/variants per base car),
matching runs through:
  1. Explicit user-linked exact aliases persisted in SQLite (`garage_cars.aliases`)
  2. Normalized ASCII text comparison (diacritics & punctuation stripped)
  3. Curated substring/prefix aliases (disambiguated longest-first)
  4. Any future/modded ACE car can still be bought directly from the Dealership
     UI using its exact live telemetry string and stored as a custom entry.
"""

from __future__ import annotations

import re
from typing import Any
import unicodedata

RESALE_RATIO = 0.70

CAR_TIERS: dict[str, dict[str, Any]] = {
    "starter": {
        "key": "starter",
        "code": "T1",
        "label": "Starter",
        "rank": 1,
        "payout_mult": 1.0,
        "custom_price": 5000.0,
    },
    "street": {
        "key": "street",
        "code": "T2",
        "label": "Street",
        "rank": 2,
        "payout_mult": 1.15,
        "custom_price": 14000.0,
    },
    "sport": {
        "key": "sport",
        "code": "T3",
        "label": "Sport",
        "rank": 3,
        "payout_mult": 1.35,
        "custom_price": 34000.0,
    },
    "super": {
        "key": "super",
        "code": "T4",
        "label": "Super / Track",
        "rank": 4,
        "payout_mult": 1.60,
        "custom_price": 85000.0,
    },
    "gt": {
        "key": "gt",
        "code": "T5",
        "label": "GT / Hyper",
        "rank": 5,
        "payout_mult": 2.00,
        "custom_price": 185000.0,
    },
}

TIER_ORDER = ("starter", "street", "sport", "super", "gt")

# Only these exact 7 Tier-1 cars can be claimed for €0 as a new-career starter.
# Additional T1 entry vehicles are sold normally in the Dealership.
FREE_STARTER_IDS: frozenset[str] = frozenset({
    "vw_golf_mk1_gti",
    "mazda_mx5_na",
    "toyota_ae86",
    "abarth_695_biposto",
    "mazda_mx5_nd",
    "alfa_giulia_sprint_gta",
    "datsun_240z",
})

# Each tuple: (catalog_id, make, name, tier, price_eur, match_tokens)
_RAW_CATALOG: list[tuple[str, str, str, str, float, tuple[str, ...]]] = [
    # --- Tier 1: Starter & Entry (only FREE_STARTER_IDS are €0 starter picks) ---
    ("vw_golf_mk1_gti", "Volkswagen", "Volkswagen Golf GTI Mk1", "starter", 3500.0, ("golf gti mk1", "golf mk1", "golf 1 gti")),
    ("mazda_mx5_na", "Mazda", "Mazda MX-5 NA", "starter", 4000.0, ("mx 5 na", "mx5 na", "miata na")),
    ("toyota_ae86", "Toyota", "Toyota Sprinter Trueno AE86", "starter", 4500.0, ("sprinter trueno", "trueno", "ae86")),
    ("abarth_695_biposto", "Abarth", "Abarth 695 Biposto", "starter", 5000.0, ("abarth 695", "695 biposto")),
    ("morgan_super_3", "Morgan", "Morgan Super 3", "starter", 5200.0, ("morgan super 3", "super 3")),
    ("mazda_mx5_nd", "Mazda", "Mazda MX-5 ND", "starter", 5500.0, ("mx 5 nd", "mx5 nd", "mx 5 cup", "mx5 cup")),
    ("alfa_giulia_sprint_gta", "Alfa Romeo", "Alfa Romeo Giulia Sprint GTA", "starter", 5500.0, ("giulia sprint gta", "sprint gta")),
    ("renault_5_gt_turbo", "Renault", "Renault 5 GT Turbo", "starter", 5500.0, ("renault 5 gt turbo", "5 gt turbo", "r5 gt turbo", "renault 5")),
    ("datsun_240z", "Datsun", "Datsun 240Z", "starter", 5800.0, ("datsun 240z", "240z")),
    ("mini_john_cooper_s", "Mini", "Mini John Cooper S Mk VI", "starter", 5800.0, ("mini john cooper s", "john cooper s", "mini cooper s", "mini john cooper", "cooper s mk")),
    ("alfa_75_turbo", "Alfa Romeo", "Alfa Romeo 75 1.8 Turbo Evoluzione", "starter", 6400.0, ("75 1 8 turbo", "75 turbo evoluzione", "alfa romeo 75", "alfa 75 turbo", "alfa 75", "75 turbo")),
    ("caterham_academy", "Caterham", "Caterham Seven Academy Racer", "starter", 7000.0, ("caterham seven academy", "seven academy", "caterham academy", "academy racer")),

    # --- Tier 2: Street (1.15x payout) ---
    ("toyota_gr86", "Toyota", "Toyota GR86", "street", 9000.0, ("toyota gr86", "gr86")),
    ("hyundai_i30_n", "Hyundai", "Hyundai i30 N", "street", 9500.0, ("i30 n", "i30n")),
    ("alfa_junior_veloce", "Alfa Romeo", "Alfa Romeo Junior Veloce", "street", 10500.0, ("junior veloce",)),
    ("alpine_a290", "Alpine", "Alpine A290", "street", 10500.0, ("alpine a290", "a290")),
    ("honda_s2000", "Honda", "Honda S2000", "street", 11500.0, ("honda s2000", "s2000")),
    ("vw_golf_8_gti_cs", "Volkswagen", "Volkswagen Golf 8 GTI Clubsport", "street", 12500.0, ("golf 8 gti", "golf gti clubsport")),
    ("ford_escort_rs_cosworth", "Ford", "Ford Escort RS Cosworth", "street", 13500.0, ("escort rs cosworth", "ford escort rs", "escort cosworth", "ford escort")),
    ("vw_golf_8_r", "Volkswagen", "Volkswagen Golf 8 R", "street", 14500.0, ("golf 8 r", "golf r")),
    ("lancia_delta_hf_evo2", "Lancia", "Lancia Delta HF Integrale Evoluzione II", "street", 14500.0, ("delta hf integrale", "lancia delta", "integrale evo", "hf integrale")),
    ("bmw_m3_e30_evo", "BMW", "BMW M3 Sport Evolution (E30)", "street", 15500.0, ("m3 sport evolution", "m3 e30")),
    ("mercedes_190e_evo2", "Mercedes-Benz", "Mercedes-Benz 190E 2.5-16 Evo II", "street", 15800.0, ("190e 2 5 16", "190e evo ii", "190e evo 2", "mercedes benz 190e", "mercedes 190e", "190e")),
    ("mazda_rx7_spirit_r", "Mazda", "Mazda RX-7 Spirit R Type A (FD)", "street", 16000.0, ("rx 7 spirit r", "rx7 spirit r", "mazda rx 7", "mazda rx7", "rx 7 fd", "rx 7")),
    ("audi_rs3_8y", "Audi", "Audi RS 3 Sportback", "street", 16500.0, ("rs 3 sportback", "rs3 sportback", "audi rs 3", "audi rs3")),
    ("alpine_a110_s", "Alpine", "Alpine A110 S", "street", 17500.0, ("alpine a110", "a110 s")),
    ("amg_a45_s", "Mercedes-AMG", "Mercedes-AMG A 45 S 4MATIC+", "street", 18000.0, ("a 45 s", "a45 s", "a45s")),
    ("peugeot_205_t16", "Peugeot", "Peugeot 205 T16", "street", 18500.0, ("peugeot 205 t16", "205 turbo 16", "205 t16")),
    ("audi_sport_quattro", "Audi", "Audi Sport quattro", "street", 19000.0, ("sport quattro",)),

    # --- Tier 3: Sport (1.35x payout) ---
    ("bmw_m3_e46_csl", "BMW", "BMW M3 CSL (E46)", "sport", 24000.0, ("m3 csl", "m3 e46")),
    ("bmw_m2_g87", "BMW", "BMW M2 (G87)", "sport", 26000.0, ("bmw m2 g87", "bmw m2")),
    ("honda_nsx_r", "Honda", "Honda NSX-R (NA1)", "sport", 27000.0, ("honda nsx r", "nsx r 92r", "nsx r", "honda nsx")),
    ("lotus_emira", "Lotus", "Lotus Emira", "sport", 28000.0, ("lotus emira", "emira")),
    ("toyota_supra_mk4", "Toyota", "Toyota Supra Turbo RZ (Mk IV)", "sport", 28500.0, ("supra turbo rz", "toyota supra", "supra mk4", "supra mk iv", "supra rz")),
    ("caterham_485_csr", "Caterham", "Caterham 485 CSR", "sport", 29000.0, ("485 csr", "caterham 485")),
    ("chevy_camaro_zl1_1le", "Chevrolet", "Chevrolet Camaro ZL1 1LE", "sport", 31000.0, ("camaro zl1", "zl1 1le")),
    ("lotus_exige_v6_cup", "Lotus", "Lotus Exige V6 Cup", "sport", 33000.0, ("exige v6",)),
    ("porsche_911_turbo_36", "Porsche", "Porsche 911 Turbo 3.6 (964)", "sport", 35000.0, ("911 turbo 3 6", "porsche 911 turbo", "porsche 964 turbo", "964 turbo", "911 turbo 964", "911 turbo")),
    ("amg_g63", "Mercedes-AMG", "Mercedes-AMG G 63", "sport", 36000.0, ("amg g 63", "amg g63")),
    ("bmw_m4_csl", "BMW", "BMW M4 CSL (G82)", "sport", 39000.0, ("m4 csl",)),
    ("audi_rs6_avant", "Audi", "Audi RS 6 Avant", "sport", 40000.0, ("rs 6 avant", "rs6 avant", "audi rs 6", "audi rs6")),
    ("bmw_m8_comp", "BMW", "BMW M8 Competition", "sport", 42000.0, ("m8 competition", "bmw m8")),
    ("alfa_giulia_gtam", "Alfa Romeo", "Alfa Romeo Giulia GTAm", "sport", 44000.0, ("giulia gtam",)),
    ("amg_gt63", "Mercedes-AMG", "Mercedes-AMG GT 63 4MATIC+", "sport", 46000.0, ("amg gt 63", "amg gt63")),

    # --- Tier 4: Super / Track (1.60x payout) ---
    ("dallara_stradale", "Dallara", "Dallara Stradale", "super", 58000.0, ("dallara stradale",)),
    ("bmw_m2_cs_racing", "BMW", "BMW M2 CS Racing", "super", 60000.0, ("m2 cs racing", "m2 csr")),
    ("porsche_718_gt4_rs", "Porsche", "Porsche 718 Cayman GT4 RS", "super", 66000.0, ("cayman gt4 rs", "718 gt4 rs", "gt4 rs")),
    ("porsche_718_gt4_cs", "Porsche", "Porsche 718 Cayman GT4 Clubsport", "super", 68000.0, ("gt4 clubsport",)),
    ("audi_r8_gt4_evo", "Audi", "Audi R8 LMS GT4 Evo", "super", 72000.0, ("r8 lms gt4", "r8 gt4")),
    ("ktm_xbow_gt4", "KTM", "KTM X-Bow GT4", "super", 72000.0, ("x bow gt4", "xbow gt4")),
    ("ferrari_purosangue", "Ferrari", "Ferrari Purosangue", "super", 78000.0, ("purosangue",)),
    ("lambo_countach_qv", "Lamborghini", "Lamborghini Countach LP5000 QV", "super", 82000.0, ("countach",)),
    ("audi_r8_v10_perf", "Audi", "Audi R8 V10 Performance quattro", "super", 84000.0, ("r8 v10 performance", "audi r8 v10", "r8 v10", "r8 performance")),
    ("porsche_911_gt3_rs", "Porsche", "Porsche 911 (992) GT3 RS", "super", 88000.0, ("911 992 gt3 rs", "911 gt3 rs", "gt3 rs")),
    ("porsche_911_gt3_cup", "Porsche", "Porsche 911 GT3 Cup", "super", 92000.0, ("911 gt3 cup", "gt3 cup")),
    ("ferrari_288_gto", "Ferrari", "Ferrari 288 GTO", "super", 96000.0, ("288 gto",)),
    ("ferrari_296_gtb", "Ferrari", "Ferrari 296 GTB", "super", 105000.0, ("296 gtb",)),
    ("dallara_exp", "Dallara", "Dallara EXP", "super", 108000.0, ("dallara exp",)),
    ("lambo_huracan_sto", "Lamborghini", "Lamborghini Huracán STO", "super", 110000.0, ("huracan sto",)),
    ("ferrari_488_challenge", "Ferrari", "Ferrari 488 Challenge Evo", "super", 115000.0, ("488 challenge",)),

    # --- Tier 5: GT / Hyper (2.00x payout) ---
    ("lambo_huracan_st_evo2", "Lamborghini", "Lamborghini Huracán Super Trofeo EVO2", "gt", 130000.0, ("huracan super trofeo", "super trofeo evo2", "super trofeo", "huracan st evo2", "huracan st")),
    ("ktm_xbow_gt2", "KTM", "KTM X-Bow GT2", "gt", 135000.0, ("x bow gt2", "xbow gt2")),
    ("maserati_gt2", "Maserati", "Maserati GT2", "gt", 140000.0, ("maserati gt2",)),
    ("audi_r8_lms_gt2", "Audi", "Audi R8 LMS GT2", "gt", 142000.0, ("r8 lms gt2", "audi r8 gt2", "r8 gt2")),
    ("amg_gt2", "Mercedes-AMG", "Mercedes-AMG GT2", "gt", 145000.0, ("mercedes amg gt2", "amg gt2")),
    ("lambo_temerario", "Lamborghini", "Lamborghini Temerario", "gt", 155000.0, ("lamborghini temerario", "temerario")),
    ("porsche_911_gt2_rs_cs", "Porsche", "Porsche 911 GT2 RS Clubsport Evo", "gt", 165000.0, ("gt2 rs clubsport", "911 gt2 rs")),
    ("bmw_m4_gt3_evo", "BMW", "BMW M4 GT3 Evo", "gt", 185000.0, ("bmw m4 gt3 evo", "m4 gt3")),
    ("audi_r8_gt3_evo2", "Audi", "Audi R8 LMS GT3 Evo II", "gt", 185000.0, ("r8 lms gt3", "r8 gt3")),
    ("ford_mustang_gt3", "Ford", "Ford Mustang GT3", "gt", 185000.0, ("mustang gt3",)),
    ("ferrari_296_gt3", "Ferrari", "Ferrari 296 GT3", "gt", 190000.0, ("296 gt3",)),
    ("porsche_935", "Porsche", "Porsche 935", "gt", 215000.0, ("porsche 935",)),
    ("porsche_911_rennsport", "Porsche", "Porsche 911 GT3 R Rennsport", "gt", 230000.0, ("rennsport",)),
    ("ferrari_f40_lm", "Ferrari", "Ferrari F40 LM", "gt", 250000.0, ("f40 lm",)),
    ("ferrari_daytona_sp3", "Ferrari", "Ferrari Daytona SP3", "gt", 270000.0, ("daytona sp3",)),
    ("ferrari_f2004", "Ferrari", "Ferrari F2004", "gt", 320000.0, ("f2004",)),
    ("ferrari_sf25", "Ferrari", "Ferrari SF-25", "gt", 320000.0, ("sf 25", "sf25")),
]

# Factory / SRO reference specs:
# catalog_id -> (year, power_hp, torque_nm, weight_kg, drivetrain, engine, gearbox, category)
_CAR_SPECS: dict[str, tuple[int, int, int, int, str, str, str, str]] = {
    # Tier 1: Starter & Entry
    "vw_golf_mk1_gti": (1983, 112, 153, 860, "FWD", "1.8L NA I4", "5-MT", "Classic Hot Hatch"),
    "mazda_mx5_na": (1990, 115, 135, 955, "RWD", "1.6L NA I4", "5-MT", "Roadster"),
    "toyota_ae86": (1985, 130, 149, 940, "RWD", "1.6L NA I4", "5-MT", "Classic Coupe"),
    "abarth_695_biposto": (2014, 190, 250, 997, "FWD", "1.4L Turbo I4", "5-MT Dog", "Pocket Rocket"),
    "morgan_super_3": (2023, 118, 150, 635, "RWD", "1.5L NA I3", "5-MT", "Three-Wheeler"),
    "mazda_mx5_nd": (2019, 184, 205, 1052, "RWD", "2.0L NA I4", "6-MT", "Roadster"),
    "alfa_giulia_sprint_gta": (1965, 115, 142, 745, "RWD", "1.6L NA I4", "5-MT", "Vintage Touring"),
    "renault_5_gt_turbo": (1989, 120, 165, 830, "FWD", "1.4L Turbo I4", "5-MT", "Youngtimer"),
    "datsun_240z": (1971, 151, 198, 1044, "RWD", "2.4L NA I6", "4-MT", "Classic GT"),
    "mini_john_cooper_s": (1992, 78, 105, 685, "FWD", "1.3L NA I4", "4-MT", "Classic Hot Hatch"),
    "alfa_75_turbo": (1987, 155, 226, 1130, "RWD", "1.8L Turbo I4", "5-MT", "Youngtimer"),
    "caterham_academy": (2023, 125, 165, 550, "RWD", "1.6L NA I4", "5-MT", "Track Lightweight"),
    # Tier 2: Street
    "toyota_gr86": (2022, 234, 250, 1276, "RWD", "2.4L NA F4", "6-MT", "Sports Coupe"),
    "hyundai_i30_n": (2021, 280, 392, 1455, "FWD", "2.0L Turbo I4", "8-DCT", "Hot Hatch"),
    "alfa_junior_veloce": (2024, 280, 345, 1590, "FWD", "Electric Motor", "1-EV", "Electric Hatch"),
    "alpine_a290": (2024, 218, 300, 1479, "FWD", "Electric Motor", "1-EV", "Electric Hatch"),
    "honda_s2000": (1999, 240, 208, 1260, "RWD", "2.0L NA I4", "6-MT", "Roadster"),
    "vw_golf_8_gti_cs": (2021, 300, 400, 1461, "FWD", "2.0L Turbo I4", "7-DCT", "Hot Hatch"),
    "ford_escort_rs_cosworth": (1994, 227, 304, 1275, "AWD", "2.0L Turbo I4", "5-MT", "Homologation"),
    "vw_golf_8_r": (2022, 320, 420, 1551, "AWD", "2.0L Turbo I4", "7-DCT", "Hot Hatch"),
    "lancia_delta_hf_evo2": (1993, 215, 314, 1340, "AWD", "2.0L Turbo I4", "5-MT", "Homologation"),
    "bmw_m3_e30_evo": (1990, 238, 240, 1200, "RWD", "2.5L NA I4", "5-MT", "Homologation"),
    "mercedes_190e_evo2": (1990, 235, 245, 1340, "RWD", "2.5L NA I4", "5-MT", "Homologation"),
    "mazda_rx7_spirit_r": (2002, 280, 314, 1270, "RWD", "1.3L TT Rotary", "5-MT", "Sports Coupe"),
    "audi_rs3_8y": (2022, 400, 500, 1570, "AWD", "2.5L Turbo I5", "7-DCT", "Hyper Hatch"),
    "alpine_a110_s": (2022, 300, 340, 1114, "RWD", "1.8L Turbo I4", "7-DCT", "Mid-Engine Coupe"),
    "amg_a45_s": (2021, 421, 500, 1625, "AWD", "2.0L Turbo I4", "8-DCT", "Hyper Hatch"),
    "peugeot_205_t16": (1984, 200, 255, 1145, "AWD", "1.8L Turbo I4", "5-MT", "Group B Road"),
    "audi_sport_quattro": (1984, 306, 350, 1300, "AWD", "2.1L Turbo I5", "5-MT", "Group B Road"),
    # Tier 3: Sport
    "bmw_m3_e46_csl": (2003, 360, 370, 1385, "RWD", "3.2L NA I6", "6-SMG", "Sports Coupe"),
    "bmw_m2_g87": (2023, 460, 550, 1700, "RWD", "3.0L TT I6", "8-AT", "Sports Coupe"),
    "honda_nsx_r": (1992, 280, 294, 1230, "RWD", "3.0L NA V6", "5-MT", "Mid-Engine Coupe"),
    "lotus_emira": (2023, 405, 420, 1458, "RWD", "3.5L SC V6", "6-MT", "Mid-Engine Coupe"),
    "toyota_supra_mk4": (1993, 326, 440, 1570, "RWD", "3.0L TT I6", "6-MT", "Sports Coupe"),
    "caterham_485_csr": (2022, 240, 206, 580, "RWD", "2.0L NA I4", "5-MT", "Track Lightweight"),
    "chevy_camaro_zl1_1le": (2018, 650, 881, 1733, "RWD", "6.2L SC V8", "6-MT", "Track Muscle"),
    "lotus_exige_v6_cup": (2015, 350, 400, 1110, "RWD", "3.5L SC V6", "6-MT", "Track Day"),
    "porsche_911_turbo_36": (1993, 360, 520, 1470, "RWD", "3.6L Turbo F6", "5-MT", "Classic Supercar"),
    "amg_g63": (2022, 585, 850, 2560, "AWD", "4.0L TT V8", "9-AT", "Performance SUV"),
    "bmw_m4_csl": (2022, 550, 650, 1625, "RWD", "3.0L TT I6", "8-AT", "Track Coupe"),
    "audi_rs6_avant": (2023, 630, 850, 2090, "AWD", "4.0L TT V8", "8-AT", "Super Wagon"),
    "bmw_m8_comp": (2021, 625, 750, 1885, "AWD", "4.4L TT V8", "8-AT", "Grand Tourer"),
    "alfa_giulia_gtam": (2021, 540, 600, 1520, "RWD", "2.9L TT V6", "8-AT", "Track Sedan"),
    "amg_gt63": (2024, 585, 800, 1970, "AWD", "4.0L TT V8", "9-AT", "Grand Tourer"),
    # Tier 4: Super / Track
    "dallara_stradale": (2018, 400, 500, 855, "RWD", "2.3L Turbo I4", "6-Seq", "Track Day"),
    "bmw_m2_cs_racing": (2020, 450, 550, 1500, "RWD", "3.0L TT I6", "7-DCT", "Cup Race"),
    "porsche_718_gt4_rs": (2022, 500, 450, 1415, "RWD", "4.0L NA F6", "7-PDK", "Track Coupe"),
    "porsche_718_gt4_cs": (2022, 500, 465, 1325, "RWD", "4.0L NA F6", "7-PDK", "GT4 Race"),
    "audi_r8_gt4_evo": (2020, 495, 550, 1460, "RWD", "5.2L NA V10", "7-DCT", "GT4 Race"),
    "ktm_xbow_gt4": (2018, 360, 500, 1000, "RWD", "2.0L Turbo I4", "6-Seq", "GT4 Race"),
    "ferrari_purosangue": (2023, 725, 716, 2033, "AWD", "6.5L NA V12", "8-DCT", "Super SUV"),
    "lambo_countach_qv": (1985, 455, 500, 1490, "RWD", "5.2L NA V12", "5-MT", "Classic Supercar"),
    "audi_r8_v10_perf": (2021, 620, 580, 1595, "AWD", "5.2L NA V10", "7-DCT", "Supercar"),
    "porsche_911_gt3_rs": (2023, 525, 465, 1450, "RWD", "4.0L NA F6", "7-PDK", "Track Supercar"),
    "porsche_911_gt3_cup": (2021, 510, 470, 1260, "RWD", "4.0L NA F6", "6-Seq", "Cup Race"),
    "ferrari_288_gto": (1984, 400, 496, 1160, "RWD", "2.9L TT V8", "5-MT", "Classic Halo"),
    "ferrari_296_gtb": (2022, 830, 740, 1470, "RWD", "3.0L TT V6 Hybrid", "8-DCT", "Supercar"),
    "dallara_exp": (2021, 500, 700, 890, "RWD", "2.3L Turbo I4", "6-Seq", "Track Special"),
    "lambo_huracan_sto": (2021, 640, 565, 1339, "RWD", "5.2L NA V10", "7-DCT", "Track Supercar"),
    "ferrari_488_challenge": (2020, 670, 760, 1340, "RWD", "3.9L TT V8", "7-DCT", "Cup Race"),
    # Tier 5: GT / Hyper
    "lambo_huracan_st_evo2": (2022, 620, 570, 1270, "RWD", "5.2L NA V10", "6-Seq", "Cup Race"),
    "ktm_xbow_gt2": (2021, 600, 720, 1048, "RWD", "2.5L Turbo I5", "6-Seq", "GT2 Race"),
    "maserati_gt2": (2023, 630, 730, 1275, "RWD", "3.0L TT V6", "6-Seq", "GT2 Race"),
    "audi_r8_lms_gt2": (2019, 640, 550, 1350, "RWD", "5.2L NA V10", "7-DCT", "GT2 Race"),
    "amg_gt2": (2023, 707, 800, 1400, "RWD", "4.0L TT V8", "6-Seq", "GT2 Race"),
    "lambo_temerario": (2025, 920, 800, 1690, "AWD", "4.0L TT V8 Hybrid", "8-DCT", "Hybrid Supercar"),
    "porsche_911_gt2_rs_cs": (2023, 700, 750, 1390, "RWD", "3.8L TT F6", "7-PDK", "GT2 Race"),
    "bmw_m4_gt3_evo": (2025, 590, 700, 1300, "RWD", "3.0L TT I6", "6-Seq", "GT3 Race"),
    "audi_r8_gt3_evo2": (2022, 585, 550, 1235, "RWD", "5.2L NA V10", "6-Seq", "GT3 Race"),
    "ford_mustang_gt3": (2024, 540, 600, 1300, "RWD", "5.4L NA V8", "6-Seq", "GT3 Race"),
    "ferrari_296_gt3": (2023, 600, 712, 1250, "RWD", "3.0L TT V6", "6-Seq", "GT3 Race"),
    "porsche_935": (2019, 700, 750, 1380, "RWD", "3.8L TT F6", "7-PDK", "Track Special"),
    "porsche_911_rennsport": (2024, 620, 550, 1240, "RWD", "4.2L NA F6", "6-Seq", "Track Special"),
    "ferrari_f40_lm": (1989, 720, 706, 1050, "RWD", "2.9L TT V8", "5-MT", "GT1 / Le Mans"),
    "ferrari_daytona_sp3": (2022, 840, 697, 1485, "RWD", "6.5L NA V12", "7-DCT", "Hypercar"),
    "ferrari_f2004": (2004, 865, 391, 605, "RWD", "3.0L NA V10", "7-Seq", "Formula 1"),
    "ferrari_sf25": (2025, 1000, 500, 800, "RWD", "1.6L T V6 Hybrid", "8-Seq", "Formula 1"),
}

_CATEGORY_PI_OFFSET: dict[str, int] = {
    "Vintage Touring": -45,
    "Three-Wheeler": -55,
    "Classic Hot Hatch": -25,
    "Classic Coupe": -20,
    "Classic GT": -25,
    "Youngtimer": -15,
    "Performance SUV": -75,
    "Super SUV": -35,
    "Super Wagon": -15,
    "Grand Tourer": 0,
    "Mid-Engine Coupe": 20,
    "Track Muscle": 40,
    "Track Coupe": 45,
    "Track Sedan": 40,
    "Track Day": 70,
    "Track Lightweight": 55,
    "Track Supercar": 95,
    "Supercar": 75,
    "Hybrid Supercar": 90,
    "Hypercar": 95,
    "GT4 Race": 125,
    "Cup Race": 145,
    "GT2 Race": 170,
    "Track Special": 185,
    "GT1 / Le Mans": 175,
    "GT3 Race": 200,
    "Formula 1": 215,
}


SINGLE_SEATER_IDS: frozenset[str] = frozenset({"ferrari_f2004", "ferrari_sf25"})


def has_passenger_seat(catalog_id: str | None) -> bool:
    """Return False for single-seat open-wheel formula cars that cannot carry riders."""
    return str(catalog_id or "") not in SINGLE_SEATER_IDS


def estimate_pi(power_hp: int, weight_kg: int, drivetrain: str, category: str) -> int:
    """Compute a clearly labeled estimated relative Performance Index (50..999).

    ACE 0.10 packs official PI scores inside `content.kspkg`, so this estimate
    combines power-to-weight, drivetrain traction, and tire/aero class offset
    until an exact in-game ACE PI integer is saved as an override.
    """
    hp_per_ton = (power_hp / max(300, weight_kg)) * 1000.0
    score = 22.0 * (hp_per_ton ** 0.50)
    if drivetrain == "AWD":
        score += 18.0
    elif drivetrain == "RWD":
        score += 8.0
    score += float(_CATEGORY_PI_OFFSET.get(category, 0))
    return max(50, min(999, int(round(score))))


def attach_car_specs(entry: dict[str, Any], catalog_id: str, pi_override: int | None = None) -> dict[str, Any]:
    """Return a copy of `entry` enriched with reference specs and PI fields."""
    spec = _CAR_SPECS.get(catalog_id)
    ace_pi = int(pi_override) if pi_override is not None else None
    if spec is None:
        return {
            **entry,
            "year": None,
            "power_hp": None,
            "torque_nm": None,
            "weight_kg": None,
            "hp_per_ton": None,
            "kg_per_hp": None,
            "drivetrain": None,
            "engine": None,
            "gearbox": None,
            "category": None,
            "est_pi": None,
            "ace_pi": ace_pi,
            "pi": ace_pi,
            "pi_verified": ace_pi is not None,
            "has_passenger_seat": has_passenger_seat(catalog_id),
        }
    year, power_hp, torque_nm, weight_kg, drivetrain, engine, gearbox, category = spec
    hp_per_ton = int(round((power_hp / weight_kg) * 1000.0))
    kg_per_hp = round(weight_kg / power_hp, 2)
    est_pi = estimate_pi(power_hp, weight_kg, drivetrain, category)
    return {
        **entry,
        "year": year,
        "power_hp": power_hp,
        "torque_nm": torque_nm,
        "weight_kg": weight_kg,
        "hp_per_ton": hp_per_ton,
        "kg_per_hp": kg_per_hp,
        "drivetrain": drivetrain,
        "engine": engine,
        "gearbox": gearbox,
        "category": category,
        "est_pi": est_pi,
        "ace_pi": ace_pi,
        "pi": ace_pi if ace_pi is not None else est_pi,
        "pi_verified": ace_pi is not None,
        "has_passenger_seat": has_passenger_seat(catalog_id),
    }

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_car_name(raw: str) -> str:
    """Fold accents/punctuation to single-spaced lowercase ASCII for robust telemetry matching."""
    decomposed = unicodedata.normalize("NFKD", str(raw or ""))
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    return _NON_ALNUM_RE.sub(" ", ascii_only).strip()


def make_custom_catalog_id(raw_model: str) -> str:
    slug = normalize_car_name(raw_model).replace(" ", "_")[:48]
    return f"custom:{slug or 'vehicle'}"


CAR_CATALOG: list[dict[str, Any]] = []
CAR_BY_ID: dict[str, dict[str, Any]] = {}
_MATCH_INDEX: list[tuple[str, str]] = []  # (normalized_token, catalog_id), longest-first

for _cid, _make, _name, _tier, _price, _tokens in _RAW_CATALOG:
    _tinfo = CAR_TIERS[_tier]
    _entry: dict[str, Any] = attach_car_specs(
        {
            "id": _cid,
            "make": _make,
            "name": _name,
            "tier": _tier,
            "tier_code": _tinfo["code"],
            "tier_label": _tinfo["label"],
            "tier_rank": _tinfo["rank"],
            "payout_mult": _tinfo["payout_mult"],
            "price_eur": _price,
            "resale_eur": round(_price * RESALE_RATIO, 0),
            "starter_eligible": _cid in FREE_STARTER_IDS,
        },
        _cid,
    )
    CAR_CATALOG.append(_entry)
    CAR_BY_ID[_cid] = _entry
    all_toks = {normalize_car_name(_name), *(normalize_car_name(t) for t in _tokens)}
    for _tok in all_toks:
        if len(_tok) >= 4:
            _MATCH_INDEX.append((_tok, _cid))

# Match the most specific token first (e.g. "m2 cs racing" before "bmw m2")
_MATCH_INDEX.sort(key=lambda pair: len(pair[0]), reverse=True)


def match_catalog_car(raw_model: str) -> dict[str, Any] | None:
    """Match a live ACE `driver.car_model` string against the curated catalog."""
    norm = normalize_car_name(raw_model)
    if not norm:
        return None
    padded = f" {norm} "
    # 1. Exact or padded word-boundary substring match (longest/most specific token wins)
    for tok, cid in _MATCH_INDEX:
        if norm == tok or f" {tok} " in padded:
            return dict(CAR_BY_ID[cid])
    # 2. Truncated 32-char prefix fallback when graphics@3086 clips the end of a long name
    if len(norm) >= 18:
        for entry in CAR_CATALOG:
            enorm = normalize_car_name(entry["name"])
            if enorm.startswith(norm):
                return dict(entry)
    return None


def tier_info(tier_key: str) -> dict[str, Any]:
    return dict(CAR_TIERS.get(tier_key, CAR_TIERS["starter"]))

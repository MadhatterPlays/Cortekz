"""Answer key for P&ID.pdf, read by eye from image crops, not by the pipeline. The app never reads this file.
Counts per tag: an interlock diamond legitimately repeats."""
import json
from pathlib import Path

DCS = "PAHH-30102 PALL-30102 PI-30102 PIC-30101 FI-30141 LAHH-30112 LALL-30112 LI-30112 TI-30131 LIC-30111 LI-30122 TAH-30131 LAHH-30122 LALL-30122 TAL-30131 LIC-30121"
PLC = "PSLL-30102 PY-30102 PSHH-30102 LY-30112 SY-30101 LSHH-30112 LSLL-30112 LY-30122 LSLL-30122 LSHH-30122 TY-30131 TSH-30131 TSL-30131 SY-30112 SY-30122"
FIELD = ("ZSH-30104 ZSL-30104 ZT-30104 FT-30141 PIT-30101 PIT-30102 PG-30105 ZT-30101 ZSH-30101 ZSL-30101 LT-30111 LG-30113 LT-30112 "
         "LT-30121 LT-30122 LG-30123 TIT-30131 ZSH-30112 ZSL-30112 ZT-30112 ZSH-30122 ZSL-30122 ZT-30122")
LOCK = {"I-30102": 3, "I-30112": 4, "I-30122": 4}
truth = {"instruments": {}, "inline": ["PSV-30103A", "PSV-30103B", "PV-30101", "BDV-30104", "SDV-30101", "SDV-30112", "SDV-30122", "LV-30111", "LV-30121"],
         "lines": ['1/2"-CI-20-30124-BC01', '28"-PT-20-30101-BC01', '3"-PT-20-30102-BC01', '2"-PT-20-30103-BC01', '2"-PT-20-30104-BC01', '2"-PT-20-30118-BC01',
                   '3"-WJ-20-30120-BC01', '3"-SA-20-30121-BC01', 'TBA-VF-20-30106-AC01', 'TBA-VF-20-30108-AC01', 'TBA-VF-20-30110-AC01', 'TBA-VF-20-30111-AC01',
                   'TBA-VF-20-30122-BC01', '24"-PV-20-30109-BC01', '4"-DC-20-30119-BC01', '12"-PW-20-30114-BC01', 'TBA-PW-20-30115-BC01'],
         "nozzles": "N1 N2 N3 N4 N5 N6A/B N7 N8A-E N9A-E N10 MW1 MW2 K1A/B/C K2A/B/C K3A/B/C K4 K5A/B K6A/B K7A/B K8 K9 K10".split(),
         "equipment": ["20VA301"]}
for names, loc in ((DCS, "DCS / shared display"), (PLC, "PLC / safety logic"), (FIELD, "Field")):
    for t in names.split():
        truth["instruments"][t] = {"count": 1, "location": loc}
for t, n in LOCK.items():
    truth["instruments"][t] = {"count": n, "location": "Interlock logic"}
assert sum(v["count"] for v in truth["instruments"].values()) == 65
Path(__file__).with_name("truth_hp_separator.json").write_text(json.dumps(truth, indent=1))

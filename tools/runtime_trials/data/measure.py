"""One bounded measurement of a team: python3 measure.py PROJECT.json REQUEST.json. Prints typed readings, the job's result.

The optics are the Engine's sensor imaging. A limit that is missed or a value that cannot be computed is a valid result,
so only a report that cannot be read fails the job.
"""
import json
import subprocess
import sys

run = subprocess.run([sys.executable, "-s", "-P", "-m", "os_optics", "project", "sensor-imaging", sys.argv[1], "--request", sys.argv[2]],
                     stdout=subprocess.PIPE)
report = json.loads(run.stdout)
readings = []
for number, field in enumerate(report["positions"][0]["fields"]):
    for name, axis in (("meridional", "radial"), ("sagittal", "perpendicular")):
        values = (field["mtf"][0][name].get("numerical") or {}).get("values") or [None]
        readings.append({"quantity": "mtf", "unit": "1", "value": values[0], "field": number, "axis": axis})
request = json.load(open(sys.argv[2], encoding="utf-8"))
print(json.dumps({"measurements": readings, "conditions": {"frequency_cyc_per_mm": request["frequencies_cyc_per_mm"][0],
                                                           "pupil_samples": request["pupil_samples"][0]}}))

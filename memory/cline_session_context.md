## [now] - hermes venv bootstrap fehlt
- Aktion: User meldet `hermes` Wrapper-Fehler → `/home/jan/.hermes/hermes-agent/venv/bin/hermes` nicht gefunden
- Dateien: `/home/jan/.local/bin/hermes` (Wrapper, zeigt auf venv/bin/hermes), `/home/jan/.hermes/hermes-agent/`
- Diagnose: kein `venv/`-Verzeichnis vorhanden, `activate` + `pyproject.toml` + `uv.lock` aber da
- Loesung vorgeschlagen: `source ./activate` (baut venv via pm), fallback `uv sync` oder `python -m pm.build_env --source . --out .venv --group dev --group test`
- Ergebnis: pending User-Run
- Naechstes: Wenn User nach Build erneut `hermes` aufruft, sollte es funktionieren. Falls Wrapper immer noch fehlschlaegt → `cat /home/jan/.local/bin/hermes` zeigen + Pfad anpassen

## [now] - launcher publication failed, venv nicht im Repo-Root
- Symptom: `./setup-hermes.sh` exit 1 bei Zeile 220 (`hermes_cli/_launchers.py "$bin_dir"`); Wrapper `/home/jan/.local/bin/hermes` zeigt auf `venv/bin/hermes`, aber weder `venv/` noch `.venv/` existieren in `/home/jan/.hermes/hermes-agent/`
- Diagnose: `pm` baut venv in zentralem Store, nicht im Repo-Root. `setup-hermes.sh` Zeile 220 ruft `hermes_cli/_launchers.py` auf um User-Wrapper zu schreiben — schlaegt fehl, hinterlaesst kaputten alten Wrapper
- Workaround vorgeschlagen: `uv sync --group dev --group test` baut `.venv/`, Wrapper manuell auf `.venv/bin/hermes` umbiegen
- Sauberer Fix vorgeschlagen: `bash -x ./setup-hermes.sh 2>&1 | tail -80` um Root Cause des Launcher-Fails zu sehen
- Ergebnis: pending User-Run
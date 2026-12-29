# Wall panel and dashboard rules

When working in `panel/` or `board/`, on a card, or on an AppDaemon app that feeds a card, read `.agents/rules/dashboards.md`. To build something
on the panel, follow `.agents/playbooks/panel-feature.md`.

## Key points

- AppDaemon is the backend of the Lovelace dashboards **and** of the panel. Both read the same sensors and call the same `script.<app>_relay`.
- Change such an interface by adding, never by renaming. Publisher first, then each front end, and remove the old part last.
- Panel path: client → gateway → Home Assistant. No entity ID, URL or service name reaches a display. The gateway writes the words, the client draws.
- One side per pull request. AppDaemon: root `VERSION`. Panel: `panel/VERSION`, and the commit identifies a release.
- A new gateway module belongs into `panel/docker/Dockerfile` and `Dockerfile.dockerignore`.
- A new or renamed health checker needs its row in `panel/gateway/panel_gateway/checker_rows.py` at once.
- Size limits are fixed. Panel CI and Board CI are not required on `main`, so check them yourself.
- No command to the live house as a test. Only the owner tries real locks and garage doors.
- `board/` writes to no real Vestaboard until the owner approves the switch. AppDaemon is the only writer.
- Public repository: no names, calendar entries, school names, camera pictures or display addresses.

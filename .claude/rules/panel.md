# Wall panel and dashboard rules

When working in `panel/` or `board/`, on a card, or on an AppDaemon app that feeds a card, read `.agents/rules/dashboards.md`. To build something
on the panel, follow `.agents/playbooks/panel-feature.md`.

## Key points

- AppDaemon is the backend of the Lovelace dashboards **and** of the panel. Both read the same sensors and call the same `script.<app>_relay`.
  Only the Lovelace photo cards step through the photos without it.
- Change such an interface by adding, never by renaming, and give new things a key of their own. Publisher first, then each front end, and
  remove the old part last.
- Panel path: client → gateway → Home Assistant. No entity ID, URL or service name reaches a display. The gateway writes the words, the client draws.
- One side per pull request. AppDaemon: root `VERSION`. Panel: the commit identifies a release, `panel/VERSION` stays.
- The gateway hears only the attributes it asks for. `dashboards.md` §3 says where to name a new one.
- A new gateway file belongs in `panel/docker/Dockerfile` and `Dockerfile.dockerignore`.
- A new or renamed health checker needs its row in `panel/gateway/panel_gateway/checker_rows.py` at once.
- Size limits are fixed. Panel CI and Board CI are not required on `main`, so check them yourself.
- No command to the live house as a test. Only the owner tries real locks and garage doors.
- `board/` writes to no real Vestaboard until the owner approves the switch. What is to change on the real board belongs in `vestaboard_apps`.
- Public repository: no names of family members, calendar entries, school names or camera pictures, and nothing from the encrypted panel files.

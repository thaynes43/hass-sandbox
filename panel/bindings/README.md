# Private view bindings

The connected client reads an explicit allowlist. It never discovers devices
or downloads a dashboard configuration. A binding selects one state and
specific attributes for one display view. It grants no service calls.

Prepare the inventory outside the source tree using the existing dashboard
as a reference. Review both the entity targets and labels. Use an object
with two keys, `source` and `labels`.

* `source` maps `home` and each of the 12 `rooms/<slug>` routes in
  [compile.py](compile.py) to an object of entity ID to display group.
  Include every route. Only use the listed domains and groups. Identical
  entities can appear in multiple views. The feed follows active views.
* `labels` maps entity IDs to plain display names. An omitted label uses
  the humanized object name. No state, access token or service definition
  belongs in this file. Review the output as private household information.

Run from the repository root with the private input and a new absolute
output path outside the repository and the served client directory.

```sh
python panel/bindings/compile.py "$PANEL_BINDINGS_FILE" < "$PANEL_INVENTORY_FILE"
```

The compiler writes a new file with mode 0600. It refuses to overwrite
existing files. The gateway validates that artifact at startup. Store it
only in approved private deployment storage. The client receives display
labels and current values with view-specific stable keys. The gateway keeps
the source identifiers. Never commit either input or output.

For school data use the existing season binary sensor and selected-schools
text helper in the lunch group. The schedule shares the season gate.
The gateway maps the countdown, notification, schedule and lunch status
sensors to short text. The source status remains available when no summary
can be produced. Images, recordings and raw nested records stay off the wire.

If a view changes, prepare and inspect a new inventory, check its mappings
and retain the previous version privately for rollback. Missing states
stay unavailable. An entity name match does not prove access under the
dedicated gateway account.

The Home lunch group uses one binary sensor to permit school information
and one text helper to select schools. Both stay inside the gateway. Binding
either helper again under a different group fails validation. An absent or
ambiguous season signal suppresses both school summaries. Out of season the
summaries are empty and the listings stay, so the panel can say when school is
back. Lunch also needs a
valid selection and menu for the requested date in America/New_York.

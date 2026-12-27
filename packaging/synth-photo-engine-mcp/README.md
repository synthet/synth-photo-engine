# synth-photo-engine-mcp

The MCP server and command line tool of the [Synth Photo Engine](https://github.com/synthet/synth-photo-engine),
without the engine itself. `synth-photo-engine-mcp mcp` starts the MCP server; `synth-photo-engine-mcp status` shows
what it can reach. `vexlum` is a shorter name of the same command.

- `api.*` actions call the running app. Set `VEXLUM_API_URL` if it isn't at `http://127.0.0.1:7860`.
- `db.query` and `db.schema` read a PostgreSQL database. Set `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD`.
- `local.*` actions read photo metadata (with exiftool), sidecars, configuration and log files, without the app or a
  database. Set `VEXLUM_LOCAL_ROOTS` to the folders they may read; the default is the folder the server was started in.
- `tool.*` and `browser.*` actions are listed but need the repository.

Installation and MCP registration:
[documentation](https://github.com/synthet/synth-photo-engine/blob/master/docs/technical/VEXLUM_MCP.md#standalone-package).

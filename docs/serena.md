# Checkout-aware Serena navigation

Use the guarded launcher when clients share a Serena connection or work across
multiple worktrees. A successful activation does not bind future requests to a
checkout. In Serena 2.1.0 the active project belongs to the server, and another
session can change it between a check and a lookup.

## Configure the stdio entry point

Use the Python executable from the environment that contains `serena-agent`.
The adapter uses Serena's Python tool registry and was tested with version 2.1.0
and its tools interface. Re-run the integration checks after an upgrade. For an
installation managed by `uv tool`, obtain the three absolute paths with

```sh
SERENA_PYTHON="$(uv tool dir)/serena-agent/bin/python"
printf '%s\n' "$SERENA_PYTHON" "$PWD/scripts/serena_mcp.py" "$PWD/examples/serena/navigation.yml"
"$SERENA_PYTHON" scripts/serena_mcp.py start-mcp-server --help
```

In the existing Serena MCP entry, replace the executable with that Python path
and prepend the script path to the existing arguments. Use `--agent-interface
tools`. Preserve client-specific contexts, explicit project bindings, server
modes and permissions. For a new entry, substitute the three paths in this
example. Use the same command and argument array in Codex TOML or the Claude,
Cursor and Antigravity MCP settings. Do not register a second server under the
same name.

```json
{
  "command": "/absolute/path/to/serena-agent/bin/python",
  "args": [
    "/absolute/path/to/toolkit/scripts/serena_mcp.py",
    "start-mcp-server", "--agent-interface", "tools",
    "--context", "/absolute/path/to/toolkit/examples/serena/navigation.yml",
    "--enable-web-dashboard", "false", "--open-web-dashboard", "false"
  ]
}
```

Merge the [shared navigation rules](../examples/AGENTS.snippet.md) into the
instruction source for the selected clients. Reconnect at a safe boundary.
The installed Serena package and running connections are unchanged. Verify that
`checkout` is required in the symbol tool schemas before relying on isolation.

## Use the right checkout

1. Resolve the intended root independently in the working directory. For Git,
   use `git rev-parse --show-toplevel` and resolve symlinks. Call
   `initial_instructions`, then activate that absolute directory with the supplied
   session and check the returned root. Pinned connections may omit activation.
2. Pass that same physical root as `checkout` on project tools. The check runs
   in the serialized tool call before reading or editing. It also checks directory
   identity and rejects escaping relative paths. A guessed root defeats the
   intent check. This is a guard against accidental cross-checkout use, not a sandbox.
3. Use distinct connections for simultaneous projects. Never switch another
   agent's connection. For an intentional change on a server you own exclusively,
   supply the previous absolute root as `switch_from` and verify the new response.
4. Scope `find_symbol` to the defining file. Inspect metadata before requesting
   large bodies. Verify kind, signature and range. Anchor the returned full path
   with `/` and preserve each overload or namespace index. Reuse this identity
   for bodies and `find_referencing_symbols`. With `compact=true` each reference
   keeps its matching lines, location, kind and enclosing symbol. Omit the option
   when more surrounding context is needed.
5. A missing symbol, an ambiguous result, a length notice and an empty map
   require different follow-up. Verify alternate files, disambiguate candidates,
   narrow oversized responses and cross-check partial results with bounded
   searches. Trace aliases, registrations, templates, macros and indirect calls.
   Report remaining gaps. Invalidate saved identities after edits, index or
   compilation changes, LSP restarts, revision changes and project switches.

## Separate project state

Serena's normal in-tree `$projectDir/.serena` already separates worktrees.
If using central storage, a template based only on `$projectFolderName` can
merge unrelated roots named, for example, `demo`. Use a full-root template
such as `/absolute/path/to/state/checkouts/$projectDir/.serena`.

The optional helper supports the specific legacy layout
`$SERENA_HOME/projects/$projectFolderName` with an expanded absolute prefix.
It requires PyYAML and filelock in the Serena environment. Leave other layouts
alone. Run at a quiet boundary with no concurrent registration changes.

```sh
"$SERENA_PYTHON" scripts/serena_state.py
"$SERENA_PYTHON" scripts/serena_state.py --apply
```

The preview validates the registry. Applying prepares directories and links
unique existing state in place. For basename collisions it copies project
settings separately without inheriting a shared index. Review those settings
for each worktree. The script never edits the registry. After inspection, set
only `project_serena_folder_location` in `serena_config.yml` to the printed
template. Retain the prior setting privately. Reconnect clients and verify
each root. For rollback restore the old setting and original launcher arguments,
then reconnect. Keep new state until reconciled. The old basename layout can
reintroduce collisions.

## Verify

Run the standard repository tests first. The optional integrations below need
Git, ripgrep, the Serena tools environment, PyYAML and its installed clangd
runtime. They create disposable Git worktrees, private registry and log
directories, use one clangd worker per server and disable background indexing.
They never activate a project on an existing connection.

```sh
"$SERENA_PYTHON" tests/serena/isolation.py
"$SERENA_PYTHON" tests/serena/regression.py
```

The first check reproduces a stale stock lookup and tests overlapping sessions
and separate servers against identically named worktrees. The second checks
known C++ bodies and callers, overload reordering, repeated namespaces,
duplicate classes, templates, truncation and incomplete results. If a newer
language server finds additional callers, inspect the fixture and the returned
evidence before updating the expected coverage.

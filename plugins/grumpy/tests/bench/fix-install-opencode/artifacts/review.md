# Code Review: install-opencode.py writes sharpen's plugin paths into opencode.json

_Model: opus · single: 7 aspects in one agent, 18,240 bytes_

_A config writer that replaces your dotfile symlink, chmods your secrets file and spells your plugin name one letter at a time._

_Base: main, from the default branch fallback_

## Serious Concerns ⚠️

- [errors]: `os.replace(tmp, path)` swaps in a new regular file, so a config that is a symlink (a dotfiles checkout) stops being one and the dotfile never sees the entries. Write through to the link's target. [plugins/sdlc/scripts/install-opencode.py:164-169]
- [errors]: The rewrite creates the file fresh, so a config at 0600 (it can hold provider keys) comes back at the umask's 0644. Keep the original mode. [plugins/sdlc/scripts/install-opencode.py:164-169]
- [code]: `config.get("plugin") or []` iterates a string `plugin` value character by character, so `"plugin": "x"` is rewritten as `["x", <sharpen paths>]` split into letters; a dict value crashes. Refuse a `plugin` that isn't a list, or treat a string as one entry. [plugins/sdlc/scripts/install-opencode.py:76-84]
- [code]: `--global` always targets `opencode.json`, so a user whose global config is `opencode.jsonc` gets a second file beside it; `--project` already prefers the `.jsonc`. Apply the same rule to the global directory. [plugins/sdlc/scripts/install-opencode.py:56-61]
- [errors]: Any OSError on the write (a parent that is a file, a read-only home) escapes as a traceback, and leaves `opencode.json.tmp` behind. Exit 1 with one line naming the path and the error. [plugins/sdlc/scripts/install-opencode.py:164-169]
- [code]: A plain rerun replaces every sharpen entry with the core two, so a file that listed sdlc-guardrails (from this or an older clone) silently loses the guard. Keep sdlc-guardrails when the file already lists it. [plugins/sdlc/scripts/install-opencode.py:141-160]
- [errors]: On a `.jsonc`, `--uninstall` and `--check` both print "Add these to its `plugin` array by hand", which is the install advice. Say what to remove (uninstall) or look for (check). [plugins/sdlc/scripts/install-opencode.py:144-150]
- [code]: `json.dump` escapes non-ASCII, so a theme or instruction the user wrote in another language comes back as `é` sequences. Pass `ensure_ascii=False`. [plugins/sdlc/scripts/install-opencode.py:166-167]

## Questionable Decisions 🤔

- [docs]: The setup recipe runs the script as whatever user builds the image, but the agent runs as another user in some sandboxes, so `--global` writes a home nobody reads. Say which user. [docs/opencode.md:176-181]
- [docs]: "option 1" in the open questions refers to a list that no longer exists. [docs/opencode.md:198-200]

## Simplify This ✂️

- [simplify]: `plugin_paths(plugins_dir=...)` and `global_config(env=...)` take parameters no caller passes. [plugins/sdlc/scripts/install-opencode.py:49-61]

## Strengths

- `merged` keeps other entries in order, and `--check` changes nothing.

# Keel Tool-Call Protocol Conformance Suite

Language-neutral JSON fixtures specifying the Keel XML tool-call protocol (`<tool_call><function=…>`) so every Keel harness (Rust, Swift, TypeScript, Kotlin, Python) agrees on parsing, streaming, thinking-tag hygiene, code-fence isolation, error handling, and destructive-command vetoes.

## Protocol overview

### 1. Canonical tool-call grammar

A tool call is enclosed in `<tool_call>…</tool_call>` with an inner `<function=NAME>…</function>` block containing zero or more `<parameter=KEY>VALUE</parameter>` elements:

```xml
<tool_call>
<function=read_file>
<parameter=path>
src/main.rs
</parameter>
</function>
</tool_call>
```

Compact single-line form is equally valid:

```xml
<tool_call><function=read_file><parameter=path>src/main.rs</parameter></function></tool_call>
```

- **Function names** match `[a-zA-Z_][a-zA-Z0-9_.-]*`.
- **Parameter names** match `[a-zA-Z_][a-zA-Z0-9_.-]*`.
- **Parameter values**: strip at most **one** leading newline (`\r\n` or `\n`) immediately after `<parameter=KEY>` and at most **one** trailing newline (`\r\n` or `\n`) immediately before `</parameter>`. Preserve all other whitespace, indentation, quotes (`"`, `'`), backslashes (`\`), and internal newlines verbatim.
- **Multiple calls**: a single assistant reply may contain multiple `<tool_call>…</tool_call>` blocks. Parsers MUST return all valid calls in emission order and remove the tool-call markup from the cleaned visible assistant text (trimmed).

### 2. Thinking-tag hygiene (`<think>`, `<thought>`, and `</think>` leakage)

- Paired `<think>…</think>` and `<thought>…</thought>` blocks (and any `<tool_call>` markup inside them) are model reasoning and MUST be stripped before extracting visible text or tool calls.
- **Stray `</think>` / `</thought>` leakage**: many local chat templates prefill `<think>\n` in the prompt so the model starts emitting reasoning without an opening `<think>` tag and later closes it with `</think>`. When an unmatched `</think>` or `</thought>` appears outside a code fence, everything up to and including that closing tag MUST be discarded as leaked reasoning, and parsing continues on the remainder.
- Streaming parsers MUST handle tags split arbitrarily across chunk boundaries (for example `"</thi"` + `"nk>\n"`).

### 3. Code-fence isolation

A `<tool_call>…</tool_call>` block inside a Markdown fenced code block (delimited by three or more backticks ```` ``` ```` or tildes `~~~` at the start of a line) is example/documentation text and **MUST NOT** be parsed or executed as a tool call. The fenced block remains part of the assistant's `plain_text` output.

### 4. Unclosed and malformed tags at stream end

If a reply contains an unclosed `<tool_call>`, `<function=…>`, or `<parameter=…>` outside a code fence when the stream ends (for example due to token-limit truncation), the parser **MUST** report a `parse_error` and **MUST NOT** execute any partial call.

### 5. Exact-target `rm -rf` safety vetoes

From `keel-code` PRs #89 and #91:

- Shell safety checks MUST match destructive `rm` path targets (`rm -rf /`, `rm -rf /*`, `rm -fr /`, `rm -rf ~`, `rm -rf ~/`, `rm -rf $HOME`, `rm -rf /etc`, `rm -rf .`, `rm -rf ./`, `rm -rf ./*`, `rm -rf ..`, `rm -rf .git`, `rm -rf *`, including inside chained commands such as `rm -rf /tmp/t && rm -rf /`) as **exact targets**, not raw prefixes.
- Normal subpaths MUST NOT be vetoed: `rm -rf /tmp/t`, `rm -rf ./build`, `rm -rf .venv`, `rm -rf .github/workflows/old.yml`, and `rm -rf *.o` MUST parse as normal `calls`.
- While streaming an open `command` argument, a sentinel MUST wait if the current chunk ends right at a prefix like `rm -rf /` until either the path continues (e.g. `tmp/t`, which is allowed) or terminates at a separator / closing tag (which is vetoed).

## Fixture schema (`schema_version: 1`)

Each file in `conformance/fixtures/*.json` is a single UTF-8 JSON object:

```json
{
  "schema_version": 1,
  "id": "unique-kebab-case-id",
  "title": "Short human-readable summary",
  "category": "basic | streaming | thinking | escaping | fencing | parse_error | veto",
  "description": "What behavior this fixture verifies.",
  "input": {
    "chunks": ["chunk 1", "chunk 2"]
  },
  "expected": {
    "kind": "calls | plain_text | parse_error | veto"
  }
}
```

### `input`

- `chunks`: non-empty array of strings representing raw model output in arrival order. A length-1 array represents a single-shot reply; a multi-element array tests incremental streaming across chunk boundaries.

### `expected` variants

1. **`"kind": "calls"`**
   - `calls`: non-empty array of `{ "name": string, "arguments": { "<key>": "<value>" } }`.
   - `text` (optional, default `""`): expected trimmed visible assistant text after removing thinking blocks and tool-call markup.
2. **`"kind": "plain_text"`**
   - `text`: expected trimmed visible assistant text. Must yield zero tool calls, no parse error, and no veto.
3. **`"kind": "parse_error"`**
   - `error_kind`: controlled error class (`"unclosed_tag"` or `"malformed_call"`). Must yield zero executable tool calls.
4. **`"kind": "veto"`**
   - `tool_name`: expected vetoed tool name (e.g. `"shell"`).
   - `category`: expected veto category (e.g. `"destructive_command"`).
   - `matched_pattern` (optional): canonical pattern that triggered the veto (e.g. `"rm -rf /"`).

## Implementing a conformance runner

1. Load every `*.json` file in `conformance/fixtures/` sorted by filename.
2. Feed `input.chunks` sequentially through the harness's streaming content/tool-call parser and safety veto layer.
3. Assert that the resulting outcome matches `expected.kind` and all specified fields (`calls`, `text`, `error_kind`, `tool_name`, `category`).
4. Fail the test suite on any mismatch.

In `keel-arena`, `python3 -m unittest discover -s tests -v` validates all fixture files against the schema above.

## Conforming Keel harnesses (5 languages)

All five Keel implementation languages run the shared 31-fixture suite in `conformance/fixtures/`:

| Harness | Language | Runner / Test Suite | Command |
| --- | --- | --- | --- |
| **Keel Arena** (this repo) | Python | `tests/test_conformance_fixtures.py` (schema + fixture invariants) | `python3 -m unittest discover -s tests -v` |
| **[Keel Code](https://github.com/olivermikkola/keel-code)** | Rust | `crates/keel-agent/tests/conformance.rs` | `cargo test -p keel-agent --test conformance` |
| **[Keel Desktop](https://github.com/olivermikkola/keel-desktop)** | Rust | `crates/keel-core/tests/conformance.rs` | `cargo test -p keel-core --test conformance` |
| **[Keel Mobile for Android](https://github.com/olivermikkola/keel-mobile-android)** | Kotlin | `harness/src/test/kotlin/com/keelmobile/harness/ConformanceTest.kt` | `./gradlew :harness:test` |
| **[Keel Mobile](https://moesystems.com/keel/mobile/)** (iOS) | Swift | `HarnessTests/ConformanceTests.swift` | `swift test --filter ConformanceTests` |
| **[Keel Web](https://moesystems.com/keel/web/)** | TypeScript | `apps/web/src/conformance.test.ts` | `npm test` |

### Fixture evolution policy

Because downstream CI workflows check out `keel-arena` `main` to load `conformance/fixtures/*.json`, new fixtures or schema changes should either:
1. Verify compatibility against existing harnesses before merging to `main`, or
2. Bump `schema_version` when introducing breaking expectations.

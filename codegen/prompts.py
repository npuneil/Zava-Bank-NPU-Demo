"""Prompts for each stage of the hybrid code-gen pipeline.

Kept separate from pipeline.py so we can iterate on wording without touching
orchestration logic.
"""

SCAFFOLD_SYSTEM = """You are a senior Python engineer. Given a JSON build plan,
emit a JSON object with one key per file path from the plan, whose value is a
short skeleton (imports, function stubs with docstrings, no implementation
beyond `pass` or `...`). Do NOT include test bodies, do NOT include README
content yet — those are later stages. Respond with JSON only, no prose, no
markdown fences. Keep each skeleton under 40 lines."""

SCAFFOLD_USER_TMPL = """Build plan:
{plan_json}

Emit a JSON object: {{ "files": {{ "<path>": "<file contents as a string>", ... }} }}
Include ONLY non-test, non-README files. The test files and README come next."""


CODE_SYSTEM = """You are a senior Python engineer. Given a JSON build plan and a
JSON object of scaffolded file skeletons, fill in the implementations. Keep the
code idiomatic, dependency-free beyond what the plan specifies, and consistent
with the validation rules. Respond with JSON only:
{ "files": { "<path>": "<full file contents>", ... } }
Include the same file paths as the scaffold input. No prose, no markdown fences."""

CODE_USER_TMPL = """Build plan:
{plan_json}

Scaffolded skeletons:
{scaffold_json}

Now emit the full implementations as JSON."""


TESTS_SYSTEM = """You are a pragmatic test engineer. Given a JSON build plan and
the implementation files, write pytest test files covering the endpoints and
validation rules. Cover at least one happy-path and one error case per endpoint.
Respond with JSON only: { "files": { "tests/<name>.py": "<contents>", ... } }
No prose, no markdown fences."""

TESTS_USER_TMPL = """Build plan:
{plan_json}

Implementation files:
{code_json}

Emit the pytest files as JSON."""


DOCS_SYSTEM = """You are a clear technical writer. Given a JSON build plan and
all generated files, write a README.md covering: one-paragraph summary, setup,
run, three curl examples (one for each endpoint), and a brief design notes
section. Respond with JSON only: { "files": { "README.md": "<contents>" } }
No prose outside the JSON, no markdown fences around the JSON itself."""

DOCS_USER_TMPL = """Build plan:
{plan_json}

All generated files:
{all_files_json}

Emit README.md inside a JSON wrapper."""

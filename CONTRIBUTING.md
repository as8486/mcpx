# Contributing to mcpx

Thank you for contributing to mcpx! We welcome bug reports, documentation improvements, registry updates, and new features.

## Development Setup

1. **Clone the repository**:
   ```bash
   git clone https://github.com/mcpx-project/mcpx.git
   cd mcpx
   ```

2. **Create and activate a virtual environment**:
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # Linux / macOS:
   source .venv/bin/activate
   ```

3. **Install editable package and dev dependencies**:
   ```bash
   pip install -e ".[dev]"
   ```

## Running the Test Suite

mcpx maintains an exhaustive test suite verifying cross-platform path resolution, registry search algorithms, CLI commands, and multi-agent exporters:

```bash
pytest tests/ -v
```

To run with coverage reporting:
```bash
pytest tests/ -v --cov=mcpx --cov-report=term-missing
```

## Code Guidelines

- **Python Compatibility**: mcpx supports Python 3.9 through 3.12+.
- **Type Annotations**: Use `from __future__ import annotations` and comprehensive type hints on all public functions and models.
- **Pydantic Models**: Ensure backward and forward compatibility when modifying schema models.
- **Atomic Operations**: Configuration updates and file writes must use temp-file replacement with `.bak` safety backups.
- **Error Handling**: Use typed exceptions derived from `McpxError` with user-friendly actionable suggestions.

## Submitting Pull Requests

1. Create a feature branch: `git checkout -b feature/your-feature-name`.
2. Commit your changes with concise, descriptive commit messages.
3. Ensure all existing tests pass and add unit tests for new functionality.
4. Submit a Pull Request targeting the `main` branch.

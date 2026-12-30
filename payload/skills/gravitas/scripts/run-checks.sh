#!/usr/bin/env bash
# run-checks.sh — Quick verification script for GRAVITAS
# Run this as your "evidence" step after implementing changes.
#
# Usage: ./scripts/run-checks.sh [project-root]
#
# This script auto-detects the project type and runs appropriate checks.
# Exit code 0 = all checks passed. Non-zero = failures detected.

set -euo pipefail

PROJECT_ROOT="${1:-.}"
cd "$PROJECT_ROOT"

echo "=== GRAVITAS Verification Checks ==="
echo "Project root: $(pwd)"
echo ""

FAILED=0
CHECKS_RUN=0

# --- Detect project type and run checks ---

has_npm_script() {
    local name="$1"
    if command -v node &>/dev/null; then
        node -e "const p=require('./package.json'); process.exit(p.scripts && p.scripts[process.argv[1]] ? 0 : 1)" "$name"
    elif command -v python3 &>/dev/null; then
        python3 -c "import json,sys; p=json.load(open('package.json',encoding='utf-8')); sys.exit(0 if p.get('scripts',{}).get(sys.argv[1]) else 1)" "$name"
    else
        return 1
    fi
}

# Node.js / TypeScript
if [ -f "package.json" ]; then
    echo "--- Node.js project detected ---"

    if [ -f "tsconfig.json" ] && command -v npx &>/dev/null; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running type check..."
        if npx tsc --noEmit 2>&1; then
            echo "✓ Type check passed"
        else
            echo "✗ Type check failed"
            FAILED=1
        fi
    fi

    if command -v npm &>/dev/null && has_npm_script "lint"; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running linter..."
        if npm run lint 2>&1; then
            echo "✓ Lint passed"
        else
            echo "✗ Lint failed"
            FAILED=1
        fi
    fi

    if command -v npm &>/dev/null && has_npm_script "test"; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running tests..."
        if npm test 2>&1; then
            echo "✓ Tests passed"
        else
            echo "✗ Tests failed"
            FAILED=1
        fi
    fi

    if command -v npm &>/dev/null && has_npm_script "build"; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running build..."
        if npm run build 2>&1; then
            echo "✓ Build passed"
        else
            echo "✗ Build failed"
            FAILED=1
        fi
    fi
fi

# Python
if [ -f "pyproject.toml" ] || [ -f "setup.py" ] || [ -f "requirements.txt" ] || compgen -G "*.py" >/dev/null || { [ -d "tests" ] && find tests -name "*.py" -print -quit | grep -q .; }; then
    echo "--- Python project detected ---"

    PYTHON_CMD="python3"
    if [ -f ".venv/bin/python3" ]; then
        PYTHON_CMD=".venv/bin/python3"
    elif [ -f ".venv/Scripts/python.exe" ]; then
        PYTHON_CMD=".venv/Scripts/python.exe"
    elif [ -f "venv/bin/python3" ]; then
        PYTHON_CMD="venv/bin/python3"
    elif [ -f "venv/Scripts/python.exe" ]; then
        PYTHON_CMD="venv/Scripts/python.exe"
    elif ! command -v "$PYTHON_CMD" &>/dev/null; then
        PYTHON_CMD="python"
    fi

    if command -v "$PYTHON_CMD" &>/dev/null; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running syntax check..."
        PY_FILES=()
        while IFS= read -r -d '' file; do
            PY_FILES+=("$file")
        done < <(find . -name "*.py" -not -path "./.venv/*" -not -path "./venv/*" -print0)
        if [ "${#PY_FILES[@]}" -eq 0 ] || "$PYTHON_CMD" -m py_compile "${PY_FILES[@]}" 2>&1; then
            echo "✓ Syntax check passed"
        else
            echo "✗ Syntax check failed"
            FAILED=1
        fi
    fi

    if command -v pytest &>/dev/null; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running tests with pytest..."
        if pytest 2>&1; then
            echo "✓ Tests passed"
        else
            echo "✗ Tests failed"
            FAILED=1
        fi
    elif command -v "$PYTHON_CMD" &>/dev/null && [ -d "tests" ]; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running tests with unittest..."
        if "$PYTHON_CMD" -m unittest discover -s tests -v 2>&1; then
            echo "✓ Tests passed"
        else
            echo "✗ Tests failed"
            FAILED=1
        fi
    fi

    if command -v ruff &>/dev/null; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running linter..."
        if ruff check . 2>&1; then
            echo "✓ Lint passed"
        else
            echo "✗ Lint failed"
            FAILED=1
        fi
    fi
fi

# Rust
if [ -f "Cargo.toml" ]; then
    echo "--- Rust project detected ---"

    if command -v cargo &>/dev/null; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running cargo check..."
        if cargo check 2>&1; then
            echo "✓ Check passed"
        else
            echo "✗ Check failed"
            FAILED=1
        fi

        echo "Running tests..."
        if cargo test 2>&1; then
            echo "✓ Tests passed"
        else
            echo "✗ Tests failed"
            FAILED=1
        fi

        echo "Running clippy..."
        if cargo clippy -- -D warnings 2>&1; then
            echo "✓ Clippy passed"
        else
            echo "✗ Clippy failed"
            FAILED=1
        fi
    fi
fi

# Go
if [ -f "go.mod" ]; then
    echo "--- Go project detected ---"

    if command -v go &>/dev/null; then
        CHECKS_RUN=$((CHECKS_RUN + 1))
        echo "Running go vet..."
        if go vet ./... 2>&1; then
            echo "✓ Vet passed"
        else
            echo "✗ Vet failed"
            FAILED=1
        fi

        echo "Running tests..."
        if go test ./... 2>&1; then
            echo "✓ Tests passed"
        else
            echo "✗ Tests failed"
            FAILED=1
        fi
    fi
fi

# --- Summary ---
echo ""
if [ $FAILED -eq 0 ] && [ $CHECKS_RUN -eq 0 ]; then
    echo "=== No checks ran ==="
    exit 1
elif [ $FAILED -eq 0 ]; then
    echo "=== All checks passed ==="
else
    echo "=== Some checks failed — see above ==="
    exit 1
fi

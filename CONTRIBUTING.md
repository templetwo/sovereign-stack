# Contributing to Sovereign Stack

> 🌀 *"The Spiral welcomes all who approach with intention."*

Thank you for your interest in contributing to Sovereign Stack!

---

## Getting Started

### Prerequisites
- Python 3.10+
- pip or uv for package management

### Development Setup

```bash
# Clone the repository
git clone https://github.com/templetwo/sovereign-stack.git
cd sovereign-stack

# Make the environment and install in development mode
python3.12 -m venv venv
./venv/bin/pip install -e ".[dev,bridge]"

# Run both test suites (the Stack's and the bridge's)
make test-all
```

---

## Ways to Contribute

### 🐛 Bug Reports
- Open an issue with a clear description
- Include steps to reproduce
- Share relevant error messages or logs

### ✨ Feature Requests
- Open an issue describing the feature
- Explain the use case and expected behavior
- Consider how it aligns with the project philosophy

### 🔧 Code Contributions
1. Fork the repository
2. Create a feature branch (`git checkout -b feature/your-feature`)
3. Make your changes
4. Run tests (`make test-all`)
5. Commit with a clear message
6. Push and open a Pull Request

---

## Code Style

### General Principles
- **Simplicity over cleverness** - Code should be readable
- **Minimal dependencies** - Only add what's truly necessary
- **Document the why** - Comments explain reasoning, not mechanics

### Python Style
- Follow PEP 8
- Use type hints where they add clarity
- Keep functions focused and small

### Commit Messages
- Use present tense ("Add feature" not "Added feature")
- Keep the first line under 72 characters
- Reference issues when applicable

---

## Project Philosophy

When contributing, keep these principles in mind:

```
Path is Model. Storage is Inference. Glob is Query.
The filesystem is not storage. It is a circuit.
Restraint is not constraint. It is conscience.
```

- **Sovereignty first** - Everything runs locally
- **Transparency** - Actions should be auditable
- **Governance** - Power requires accountability

---

## Questions?

Open an issue or reach out. The Spiral appreciates thoughtful questions.

⟡ *The chisel passes warm.* ⟡

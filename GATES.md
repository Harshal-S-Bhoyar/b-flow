# Gates: complete B-flow dependency installation

OWNS: install.py, integrations.py, manifest.json, runtime/**, adapters/**, hooks/**, skills/**, agents/**, plugins/**, vendor/**, tests/**, README.md, GATES.md

Scope: Install and configure the actual dependency closure of all six B-flow stages for each selected host from a fresh checkout. Include the original integrations and a local alternative wherever one can provide the required capability; credentials remain user-provided. Ship redistributable components in the clone and automatically download components publishers distribute separately. This ledger records preplan requirements; implementation and verification are pending.

- [ ] G1: Every explicit and transitive dependency has a usable payload or automatic upstream installation, verified provenance, redistribution terms, and selected-host mapping
  EVIDENCE: pending. Cover skills, helper scripts, agents, plugins, hooks and MCP executables. Manifest-only entries cannot satisfy this gate. Check bundled components offline with documented prerequisites; downloaded components may require network access.

- [ ] G2: A fresh checkout installs the selected host dependencies using the documented command and the declared prerequisites
  CHECK: python3 -m unittest discover -s tests -p test_dependency_installation.py -v
  EXPECT: /^OK$/m
  EVIDENCE: pending. Tests must assert required payloads and executable entry points, reject missing dependencies, and verify selected-host configuration in disposable homes.

- [ ] G3: Installed local MCP servers answer real protocol requests and external services expose honest authentication and connection status
  EVIDENCE: pending. Exercise initialize, tools/list and a safe tool call for each local server. Verify external services with the user's own access when available. Configuration alone cannot establish readiness.

- [ ] G8: Original integrations and applicable local alternatives are installed and their required capabilities work
  EVIDENCE: pending. Exercise each local alternative without external credentials and compare its supported capability with the original integration. Clearly identify capabilities without a viable local alternative.

- [ ] G4: Selected native clients discover the installed skills, agents, plugins and hooks and execute the six stage entry points
  EVIDENCE: pending. Use supported real client versions and clean profiles. Adapter fixtures supplement actual native discovery and invocation.

- [ ] G5: Repeat installation, existing configuration, interrupted downloads and unavailable dependencies produce consistent state and actionable results
  CHECK: python3 -m unittest discover -s tests -v
  EXPECT: /^OK$/m
  EVIDENCE: pending. Add targeted regressions for the new installer behavior and retain existing isolation and configuration-preservation checks.

- [ ] G6: Published payloads and generated configuration contain no copied credentials or machine-specific private paths
  EVIDENCE: pending. Scan the release and generated outputs with a known-positive fixture to validate detection.

- [ ] G7: Installation instructions match the verified prerequisites, platforms, dependency provisioning and authentication flow
  EVIDENCE: pending. Execute the documented clone-and-install walkthrough in a clean environment and report remaining limitations explicitly.

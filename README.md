# Scaffold

Scaffold helps coding agents working on the same project agree on API contracts. When two agents propose different request or response fields for the same endpoint, the dashboard surfaces the conflict and the agents can retrieve the registered contract.

## Follow a conflict from proposal to resolution

1. One agent registers a login endpoint that accepts an email address and password.
2. Another proposes the same endpoint with a username field. Scaffold compares the two shapes and records the conflicting fields as a blocker.
3. The second agent retrieves the shared contract before continuing. Follow the [two-agent demo](docs/demo-conflict-scenario.md) to see the events and expected results.

## Working with Scaffold

| Task | Guide |
| --- | --- |
| Integrate a service | [API contracts](docs/API_CONTRACTS.md) |
| Configure a deployment | [Deployment guide](docs/DEPLOYMENT.md) |
| Operate the running system | [Operations guide](docs/OPERATIONS.md) |

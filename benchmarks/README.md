# ProofCI consumer timing fixtures

These benchmark copies live in the demo repository. The sources and licenses come from the upstream projects. The ProofCI policies and proofs for the two upstream Rust crates are benchmark additions. Each crate has a generated Cargo.lock for reproducible dependency resolution.

| Workload | Source and scope |
| --- | --- |
| ledger | The existing Rust ProofCI demo, with its normal Cargo dependency. |
| semver | dtolnay/semver at 280ebcb6edac3aa4cdc545dbff8a26c5ac4861fe. Crate source and metadata. One decimal-digit formatting rule. |
| fastrand | smol-rs/fastrand at 7a1cc2c69ebde6cb3442809213db3fe19a2cb0ba. Crate source and metadata. One arithmetic helper must return for every u32 input pair. |
| ts-real | The ProofCI v0.3.0 fixture containing three functions from Uniswap/sdks and actualbudget/actual. See its README for attribution and five guarantees. |
| uniswap | Uniswap/sdks at 187a621, entire liquidity-launcher-sdk package with its original package manifest and source. Uses the first three price guarantees from ts-real. Sibling workspace packages and the root Bun workspace are outside this fixture. |

The workflow runs a behavior-preserving edit against a pinned parent. Each matrix replica runs the same check twice on one GitHub-hosted runner. The second invocation can reuse the Docker image. ProofCI still runs its normal fetch, translation, and proof stages. Uploaded report artifacts and timestamped workflow logs record verification outcomes and phases.

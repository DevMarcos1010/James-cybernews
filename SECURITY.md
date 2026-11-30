# Security monitoring

## Automated checks

The repository runs the following checks on pushes and pull requests. CodeQL also runs weekly.

| Area | Automated coverage |
| --- | --- |
| Secrets | Tests scan unignored repository files for common Telegram, Google, OpenAI, AWS, GitHub, and private-key formats. Runtime environment and state files stay excluded by `.gitignore`. |
| Python static analysis | Bandit and CodeQL `security-extended` scan Python code. CodeQL also scans GitHub Actions workflow files. |
| Dependencies and supply chain | `pip-audit` checks runtime and development dependency trees. Dependabot opens weekly update pull requests for Python packages and GitHub Actions. Actions in workflows are pinned to full commit SHAs and checked by a regression test. |
| Access control and input boundaries | Unit tests cover the Telegram user allowlist, private-chat restriction, state-file path containment, HTTPS-only fixed feed allowlist, plain-text Telegram output, and feed response size limit. |
| State integrity and failure handling | Tests cover legacy state normalization, atomic state-file writes with private permissions, and Gemini fallback status handling. |
| Cloud infrastructure as code | Trivy scans explicitly selected, unignored IaC files under `infra/` when present. The scanner is installed from its versioned upstream release with checksum verification. No cloud IaC or deployment configuration is present yet. |

These checks cover relevant parts of the [OWASP Top 10:2025](https://top10.owasp.org/), including access control, security misconfiguration, software supply-chain failures, injection boundaries, insecure design, authentication, data integrity, and exceptional conditions. This is targeted coverage for a private Telegram bot, not a certification or complete test of every OWASP category. The bot does not implement its own cryptography or a cloud web server.

## Cloud deployment boundary

The repository can scan infrastructure definitions checked into `infra/`; it cannot inspect live cloud resources. When choosing a cloud provider, keep infrastructure in reviewed code, enable the provider's native configuration and threat monitoring, centralize audit logs and alerts, use a managed secret store and least-privilege service identity, and protect production deployment credentials with a restricted deployment environment. Add provider-specific checks and alert tests when the provider and deployment design are selected.

Enable Dependabot alerts and security updates in the GitHub repository's **Settings → Security and analysis**. The checked-in Dependabot schedule creates version-update pull requests; repository settings control vulnerability alerts and automated security updates.

# Conformance table

Each language's library gives the same answers for the same policy. These files check it.

| file | holds |
|---|---|
| `../src/oneberth_access/model.conf` | the Casbin model, the same for every application |
| `policy.csv` | a policy that uses every kind of rule |
| `cases.csv` | the roles of a caller, a resource, an action, and the expected answer |

- A case with several roles joins them with `|`. A case may hold no role.
- A library reads `policy.csv` by the rules of [access.md](../../../docs/specs/access.md),
  "The policy file", then answers every line of `cases.csv`.
- The Python library runs the table in `tests/test_access_policy.py`.

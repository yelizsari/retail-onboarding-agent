Blind eval, backend `hybrid-claude-code`, threshold 0.8, model `claude-opus-5-5`

| Dataset | Columns | Auto-accepted | Auto correct | Silent errors | To human | Top suggestion correct | Headers in synonym list |
|---|---|---|---|---|---|---|---|
| rossmann | 18 | 18 | 17 | 1 | 0 (0%) | 17 (94%) | 22% |
| favorita | 10 | 10 | 10 | 0 | 0 (0%) | 10 (100%) | 30% |
| ALL | 28 | 28 | 27 | 1 | 0 (0%) | 27 (96%) | - |

Errors (suggestion not in the accepted set):

- rossmann.`Sales` -> `qty` (truth ['gross_amount', 'net_amount'], score 1.00, auto)

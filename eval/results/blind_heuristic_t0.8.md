Blind eval, backend `heuristic`, threshold 0.8

| Dataset | Columns | Auto-accepted | Auto correct | Silent errors | To human | Top suggestion correct | Headers in synonym list |
|---|---|---|---|---|---|---|---|
| rossmann | 18 | 16 | 15 | 1 | 2 (11%) | 16 (89%) | 22% |
| favorita | 10 | 8 | 8 | 0 | 2 (20%) | 9 (90%) | 30% |
| ALL | 28 | 24 | 23 | 1 | 4 (14%) | 25 (89%) | - |

Errors (suggestion not in the accepted set):

- rossmann.`Sales` -> `qty` (truth ['gross_amount', 'net_amount'], score 1.00, auto)
- rossmann.`StoreType` -> `store_name` (truth [None], score 0.61, pending)
- favorita.`id` -> `sku` (truth [None], score 0.55, pending)

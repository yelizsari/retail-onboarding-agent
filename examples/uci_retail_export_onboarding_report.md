# Onboarding report: `uci_retail_export.csv`

Generated 2026-12-03 01:28 · mapper `heuristic` · confidence threshold 0.8 · layout `d5f29d56c9ab`

## Summary

- **1,000** rows, **11** raw columns
- **4** of 12 canonical fields mapped (4 columns mapped automatically, 4 left unmapped automatically, 0 decided by a reviewer, **3 still pending**)
- Missing required fields: `store_id`
- Data quality: **0 error(s)**, 2 warning(s)

## Column mapping

| Raw column | Canonical field | Score | Decision | Reviewed by human | Type | Reason |
|---|---|---|---|---|---|---|
| `QTY` | `qty` | 1.00 | auto-accepted | no | integer | header 'QTY' ~ 'qty' (1.00), type integer fits number |
| `Country` | - | 1.00 | auto: no field | no | string | no canonical field matches header and type |
| `Product Code` | `sku` | 1.00 | auto-accepted | no | string | header 'Product Code' ~ 'product_code' (1.00), type string fits string |
| `Bölge` | - | 1.00 | auto: no field | no | string | no canonical field matches header and type |
| `CustomerID` | `store_id ?` | 0.55 | **needs decision** | no | integer | header 'CustomerID' ~ 'store_id' (0.47), type integer fits string |
| `Price` | `unit_cost ?` | 0.61 | **needs decision** | no | number | header 'Price' ~ 'cost_price' (0.47), type number fits number |
| `Invoice` | - | 1.00 | auto: no field | no | string | no canonical field matches header and type |
| `Notlar` | - | 1.00 | auto: no field | no | string | no canonical field matches header and type |
| `Item Desc` | `product_name` | 0.91 | auto-accepted | no | string | header 'Item Desc' ~ 'item_description' (0.88), type string fits string |
| `Fatura_No` | `- ?` | 0.45 | **needs decision** | no | integer | best candidate scored 0.55 or its field was taken |
| `Islem Tarihi` | `date` | 1.00 | auto-accepted | no | date | header 'Islem Tarihi' ~ 'islem_tarihi' (1.00), type date fits date |

Optional canonical fields not present: `category`, `store_name`, `gross_amount`, `net_amount`, `unit_cost`, `promo_flag`, `return_flag`

## Data quality findings

### WARNING · `negative_values` · 21 affected

21 rows have negative qty; 0 of them are flagged as returns.

| row | sku | product_name | date | qty |
|---|---|---|---|---|
| 77 | 22892 | SET OF SALT AND PEPPER TOADSTOOLS | 2010-12-01 | -7.0 |
| 185 | 22187 | GREEN CHRISTMAS TREE CARD HOLDER | 2010-12-02 | -1.0 |
| 187 | 21527 | RED RETROSPOT TRADITIONAL TEAPOT | 2010-12-02 | -3.0 |
| 308 | 22769 | CHALKBOARD KITCHEN ORGANISER | 2010-12-05 | -8.0 |
| 428 | 22747 | POPPY'S PLAYHOUSE BATHROOM | 2010-12-06 | -6.0 |

### WARNING · `date_gaps` · 2 affected

2 calendar days between 2010-12-01 and 2010-12-13 have no rows at all: 2010-12-04, 2010-12-11

| missing_date |
|---|
| 2010-12-04 |
| 2010-12-11 |

Rules not run: `duplicate_key` (needs store_id); `net_exceeds_gross` (needs gross_amount, net_amount); `unknown_store_id` (needs store_id); `category_cardinality` (needs category)

## Questions for the retailer

1. **Column `CustomerID`** - what does it contain? Samples: `12583.00`, `14688.00`, `17809.00`, `15311.00`, `16098.00`. Our best guess is `store_id` (confidence 0.55).
2. **Column `Price`** - what does it contain? Samples: `1.95`, `1.65`, `1.45`, `1.69`, `14.95`. Our best guess is `unit_cost` (confidence 0.61).
3. **Column `Fatura_No`** - what does it contain? Samples: `86556179`, `67326551`, `56002282`, `34280803`, `37704647`. We found no matching field (confidence 0.45).
4. **Missing required field `store_id`** (Identifier of the selling location (physical store, warehouse or online channel).) - can you add it to the export, or tell us which column holds it?
5. **negative_values** (21 affected) - Do negative quantities/amounts mean returns or cancellations? Should they be kept as returns, netted against sales, or removed?
6. **date_gaps** (2 affected) - Were all stores closed on these days, or is the export missing them?

## Output

Cleaned data: `uci_retail_export.parquet` (1,000 rows, columns: `sku`, `product_name`, `date`, `qty`). Values that failed to parse are null; no rows were dropped.

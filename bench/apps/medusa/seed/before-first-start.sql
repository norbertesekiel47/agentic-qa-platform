-- Benchmark additions that must be in place before the backend's first start,
-- which fills the search index. Ours, not upstream: see README.md, "Seeded data".
-- Run on a database that holds upstream's migrations and seed.
BEGIN;

-- A fixed, public key: the storefront sends it on every store call.
UPDATE api_key
  SET token = 'pk_medusa-bench-public-fixture', redacted = 'pk_med***ure'
  WHERE type = 'publishable';

-- Our own photos, served by the gateway, under upstream's file names.
UPDATE image
  SET url = regexp_replace(url, '^https://[^/]+/', '/bench-media/');
UPDATE product
  SET thumbnail = regexp_replace(thumbnail, '^https://[^/]+/', '/bench-media/');

-- One size of the T-shirt costs more than the others: XL, in both colors.
UPDATE price
  SET amount = 12, raw_amount = '{"value": "12", "precision": 20}'
  FROM product_variant_price_set AS link
  JOIN product_variant AS variant ON variant.id = link.variant_id
  WHERE price.price_set_id = link.price_set_id
    AND price.currency_code = 'eur'
    AND variant.sku IN ('SHIRT-XL-BLACK', 'SHIRT-XL-WHITE');

COMMIT;

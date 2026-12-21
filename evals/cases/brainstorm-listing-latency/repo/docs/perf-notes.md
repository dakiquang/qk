# Performance notes

Measured 16/12 on 48,213 products across 37 categories. Largest category: 6,900 products.

- Listing p95 in the largest category: 2.4 s. Target: 300 ms.
- Listing p95 in a category under 500 products: about 40 ms.
- Traffic: about 60% of listing requests hit the largest category.

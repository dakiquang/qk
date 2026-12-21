import sqlite3

PAGE_SIZE = 24


def list_products(conn: sqlite3.Connection, category: str, page: int) -> list[dict]:
    # Loads every product in the category, sorts in Python, then slices the page.
    rows = conn.execute(
        "SELECT id, name, price_cents FROM products WHERE category = ?",
        (category,),
    ).fetchall()
    rows.sort(key=lambda row: (row[2], row[0]))
    start = (page - 1) * PAGE_SIZE
    return [{"id": r[0], "name": r[1], "price_cents": r[2]} for r in rows[start:start + PAGE_SIZE]]

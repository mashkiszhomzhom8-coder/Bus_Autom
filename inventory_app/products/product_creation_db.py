"""Shared database helpers for creating product variants."""
from datetime import date
from inventory_app.core.database import get_active_season_id

def initialize_new_products_in_current_season(conn, groups):
    """
    Создаёт для новых товаров нулевой остаток текущего сезона.
    """

    season_id = get_active_season_id(conn)

    new_product_ids = []

    for group in groups:
        new_product_ids.extend(group["new_ids"])

    if not new_product_ids:
        return

    # Для новых товаров фиксируем нулевой стартовый остаток сезона.
    for product_id in new_product_ids:
        conn.execute(
            """
            INSERT INTO season_opening_stock (
                season_id,
                product_id,
                opening_stock
            )
            VALUES (?, ?, ?);
            """,
            (
                season_id,
                product_id,
                0,
            ),
        )

    # Одна инвентаризация на всю пачку добавленных товаров.
    cursor = conn.execute(
        """
        INSERT INTO inventory_check (
            season_id,
            date
        )
        VALUES (?, ?);
        """,
        (
            season_id,
            date.today().isoformat(),
        ),
    )

    inventory_check_id = cursor.lastrowid

    for product_id in new_product_ids:
        conn.execute(
            """
            INSERT INTO inventory_items (
                inventory_check_id,
                product_id,
                expected_remain,
                actual_remain,
                difference
            )
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                inventory_check_id,
                product_id,
                0,
                0,
                0,
            ),
        )


def validate_new_products(conn, groups):
    for group in groups:
        for product in group["products"]:
            row = conn.execute(
                """
                SELECT id, active
                FROM products
                WHERE name = ? AND size = ?
                """,
                (product["name"], product["size"]),
            ).fetchone()

            if row is None:
                continue

            product_id, active = row
            printable_size = (product["size"] if product["size"] != "" else "без размера")

            if active == 1:
                raise ValueError(f"Товар уже существует:\n {product_id}. {product['name']} {printable_size}")

            raise ValueError(f"Товар уже есть в БД, но он неактивен:\n"
                f"{product_id}. {product['name']} {printable_size}\n\n"
                f"Его нужно восстановить, а не создавать заново."
            )


def insert_products_into_db(conn, groups):
    for group in groups:
        for product in group["products"]:
            cursor = conn.execute(
                """
                INSERT INTO products
                    (name, size, price, current_stock, active)
                VALUES
                    (?, ?, ?, 0, 1)
                """,
                (
                    product["name"],
                    product["size"],
                    product["price"],
                ),
            )

            group["new_ids"].append(cursor.lastrowid)



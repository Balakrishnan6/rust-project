import argparse

from api_database import connect_database, reset_managed_schema


def main():
    parser = argparse.ArgumentParser(
        description="Delete and recreate only Laptop Usage Tracker tables."
    )
    parser.add_argument(
        "--database-name",
        required=True,
        help="Must exactly match the PostgreSQL database to reset.",
    )
    parser.add_argument(
        "--confirm-reset",
        action="store_true",
        required=True,
        help="Explicitly confirm that all tracker accounts and tracking data will be deleted.",
    )
    arguments = parser.parse_args()

    connection = connect_database()
    try:
        reset_managed_schema(connection, arguments.database_name)
    finally:
        connection.close()
    print("Tracker tables reset in database {!r}.".format(arguments.database_name))


if __name__ == "__main__":
    main()

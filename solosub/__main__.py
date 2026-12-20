import sys

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--domestic":
        from .domestic.launch import entrypoint

        sys.exit(entrypoint(sys.argv[2:]))
    else:
        from .cli import entrypoint

        entrypoint()

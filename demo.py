#!/usr/bin/env python3
"""Interactive demo for the semantic cache.

Run from inside the project's virtualenv. Requires `requests` (pip install requests).

Commands:
  ask <question>            Send a query through the cache
  threshold <value>         Update the similarity threshold (e.g. 0.80)
  clear                     Clear the cache
  list                      Show what's currently in the cache
  show-threshold            Show the current threshold
  help                      Show this help
  quit                      Exit
"""

import os
import sys
import json
import time
import subprocess

import boto3
import requests


# Find resources by querying CloudFormation. Could also hardcode these
# if you want the script to be self-contained.
STACK_NAME = "SemanticCacheDemoStack"
REGION = "us-east-1"


def shell(cmd):
    """Run a shell command and return its stdout."""
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return result.stdout.strip()


def get_api_url():
    """Pull the API URL from CloudFormation outputs."""
    cf = boto3.client("cloudformation", region_name=REGION)
    resp = cf.describe_stacks(StackName=STACK_NAME)
    outputs = resp["Stacks"][0].get("Outputs", [])
    for output in outputs:
        if "CacheApiEndpoint" in output["OutputKey"]:
            return output["OutputValue"].rstrip("/")
    raise RuntimeError("Could not find API URL in stack outputs")


def get_function_names():
    """Find the router and setup Lambda function names."""
    client = boto3.client("lambda", region_name=REGION)
    paginator = client.get_paginator("list_functions")
    router = None
    setup = None
    for page in paginator.paginate():
        for fn in page["Functions"]:
            name = fn["FunctionName"]
            if "RouterFunction" in name:
                router = name
            elif "SetupFunction" in name:
                setup = name
    if not router or not setup:
        raise RuntimeError(f"Missing function. Router={router}, Setup={setup}")
    return router, setup


# Colors for terminal output.
class Color:
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BLUE = "\033[94m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    END = "\033[0m"


def ask(api_url, question):
    """Send a query and pretty-print the result."""
    print(f"{Color.DIM}Sending: {question}{Color.END}")

    start = time.time()
    try:
        response = requests.post(
            api_url,
            json={"query": question},
            timeout=90,
        )
        response.raise_for_status()
    except requests.RequestException as e:
        print(f"{Color.RED}Request failed: {e}{Color.END}")
        return

    elapsed_ms = int((time.time() - start) * 1000)
    data = response.json()

    cache_hit = data.get("cache_hit", False)
    similarity = data.get("similarity")
    response_text = data.get("response", "").strip()

    if cache_hit:
        sim_str = f" (similarity {similarity:.4f})" if similarity is not None else ""
        print(f"{Color.GREEN}{Color.BOLD}CACHE HIT{Color.END}{sim_str}")
    else:
        print(f"{Color.YELLOW}{Color.BOLD}CACHE MISS{Color.END} (called Nova)")

    print(f"{Color.DIM}Latency: {elapsed_ms} ms{Color.END}")
    print()
    print(response_text)
    print()


def set_threshold(router_fn, value):
    """Update the Lambda env var without redeploying."""
    try:
        value = float(value)
    except ValueError:
        print(f"{Color.RED}Threshold must be a number between 0 and 1{Color.END}")
        return

    if not (0 <= value <= 1):
        print(f"{Color.RED}Threshold must be between 0 and 1{Color.END}")
        return

    client = boto3.client("lambda", region_name=REGION)
    current = client.get_function_configuration(FunctionName=router_fn)
    env = current.get("Environment", {}).get("Variables", {}).copy()
    env["SIMILARITY_THRESHOLD"] = str(value)
    client.update_function_configuration(
        FunctionName=router_fn,
        Environment={"Variables": env},
    )

    # Lambda updates are eventually consistent. Wait for it to stabilize.
    print(f"{Color.DIM}Waiting for config update...{Color.END}", end="", flush=True)
    waiter = client.get_waiter("function_updated")
    waiter.wait(FunctionName=router_fn)
    print(" done.")
    print(f"{Color.GREEN}Threshold set to {value}{Color.END}")
    print()


def show_threshold(router_fn):
    """Print the current threshold."""
    client = boto3.client("lambda", region_name=REGION)
    current = client.get_function_configuration(FunctionName=router_fn)
    threshold = current.get("Environment", {}).get("Variables", {}).get(
        "SIMILARITY_THRESHOLD", "unknown"
    )
    print(f"Current threshold: {Color.BOLD}{threshold}{Color.END}")
    print()


def clear_cache(setup_fn):
    """Invoke the setup Lambda with clear_cache=true."""
    client = boto3.client("lambda", region_name=REGION)
    print(f"{Color.DIM}Clearing cache...{Color.END}", end="", flush=True)
    response = client.invoke(
        FunctionName=setup_fn,
        Payload=json.dumps({"clear_cache": True}),
    )
    payload = json.loads(response["Payload"].read())
    if response.get("FunctionError"):
        print(f" {Color.RED}error{Color.END}")
        print(payload)
    else:
        body = json.loads(payload.get("body", "{}"))
        print(f" {Color.GREEN}{body.get('message', 'done')}{Color.END}")
    print()


def list_cache(api_url):
    """Print what's currently in the cache. Requires the list endpoint
    which we haven't built; for now, just suggest an alternative."""
    print(f"{Color.DIM}Cache contents available via direct Aurora query.{Color.END}")
    print(f"{Color.DIM}Use the AWS console or psql via a bastion to inspect.{Color.END}")
    print()


def print_help():
    print("""
Commands:
  ask <question>       Send a query through the cache
  threshold <value>    Set similarity threshold (e.g. 0.80)
  show-threshold       Show current threshold
  clear                Clear the cache
  help                 Show this help
  quit                 Exit
""")


def main():
    print(f"{Color.BOLD}Semantic cache demo{Color.END}")
    print(f"{Color.DIM}Looking up resources...{Color.END}")

    try:
        api_url = get_api_url()
        router_fn, setup_fn = get_function_names()
    except Exception as e:
        print(f"{Color.RED}Setup error: {e}{Color.END}")
        sys.exit(1)

    print(f"{Color.DIM}API:    {api_url}{Color.END}")
    print(f"{Color.DIM}Router: {router_fn}{Color.END}")
    print(f"{Color.DIM}Setup:  {setup_fn}{Color.END}")
    print()
    show_threshold(router_fn)

    print_help()

    while True:
        try:
            line = input(f"{Color.BLUE}cache> {Color.END}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue

        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else None

        if cmd in ("quit", "exit", "q"):
            break
        elif cmd == "ask":
            if not arg:
                print(f"{Color.RED}Usage: ask <question>{Color.END}\n")
                continue
            ask(api_url, arg)
        elif cmd == "threshold":
            if not arg:
                print(f"{Color.RED}Usage: threshold <value>{Color.END}\n")
                continue
            set_threshold(router_fn, arg)
        elif cmd == "show-threshold":
            show_threshold(router_fn)
        elif cmd == "clear":
            clear_cache(setup_fn)
        elif cmd in ("help", "?"):
            print_help()
        else:
            # Treat anything else as a question, for convenience.
            ask(api_url, line)


if __name__ == "__main__":
    main()

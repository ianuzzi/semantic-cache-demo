#!/usr/bin/env python3
import aws_cdk as cdk
from semantic_cache_demo.semantic_cache_demo_stack import SemanticCacheDemoStack


app = cdk.App()
stack = SemanticCacheDemoStack(app, "SemanticCacheDemoStack")

cdk.Tags.of(app).add("Project", "semantic-cache-demo")
cdk.Tags.of(app).add("Environment", "demo")

app.synth()

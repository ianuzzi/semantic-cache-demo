import aws_cdk as core
import aws_cdk.assertions as assertions

from semantic_cache_demo.semantic_cache_demo_stack import SemanticCacheDemoStack

# example tests. To run these tests, uncomment this file along with the example
# resource in semantic_cache_demo/semantic_cache_demo_stack.py
def test_sqs_queue_created():
    app = core.App()
    stack = SemanticCacheDemoStack(app, "semantic-cache-demo")
    template = assertions.Template.from_stack(stack)

#     template.has_resource_properties("AWS::SQS::Queue", {
#         "VisibilityTimeout": 300
#     })

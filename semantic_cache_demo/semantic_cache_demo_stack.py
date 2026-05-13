from aws_cdk import (
    Stack,
    Duration,
    RemovalPolicy,
    aws_ec2 as ec2,
    aws_rds as rds,
    aws_lambda as lambda_,
    aws_apigateway as apigw,
    aws_iam as iam,
)
from constructs import Construct


class SemanticCacheDemoStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ---- VPC and networking ---------------------------------------------

        self.vpc = ec2.Vpc(
            self,
            "CacheVpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="isolated",
                    subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
                    cidr_mask=24,
                ),
            ],
        )

        self.vpc.add_interface_endpoint(
            "BedrockEndpoint",
            service=ec2.InterfaceVpcEndpointAwsService.BEDROCK_RUNTIME,
            subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
            ),
        )

        self.vpc.add_interface_endpoint(
            "SecretsEndpoint",
            service=ec2.InterfaceVpcEndpointAwsService.SECRETS_MANAGER,
            subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
            ),
        )

        # ---- Aurora ---------------------------------------------------------

        self.db_security_group = ec2.SecurityGroup(
            self,
            "DbSecurityGroup",
            vpc=self.vpc,
            description="Allow Lambda to reach Aurora",
            allow_all_outbound=True,
        )

        self.db_cluster = rds.DatabaseCluster(
            self,
            "CacheDb",
            engine=rds.DatabaseClusterEngine.aurora_postgres(
                version=rds.AuroraPostgresEngineVersion.VER_16_4,
            ),
            credentials=rds.Credentials.from_generated_secret(
                "cache_admin",
                secret_name="semantic-cache-db-credentials",
            ),
            writer=rds.ClusterInstance.serverless_v2(
                "writer",
                publicly_accessible=False,
            ),
            serverless_v2_min_capacity=0,
            serverless_v2_max_capacity=1.0,
            vpc=self.vpc,
            vpc_subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
            ),
            security_groups=[self.db_security_group],
            default_database_name="cachedb",
            removal_policy=RemovalPolicy.DESTROY,
            deletion_protection=False,
        )

        # ---- Lambda shared networking ---------------------------------------

        self.lambda_security_group = ec2.SecurityGroup(
            self,
            "LambdaSecurityGroup",
            vpc=self.vpc,
            description="Lambda router function",
            allow_all_outbound=True,
        )

        self.db_security_group.add_ingress_rule(
            peer=self.lambda_security_group,
            connection=ec2.Port.tcp(5432),
            description="Lambda to Aurora",
        )

        # ---- Router Lambda --------------------------------------------------

        self.router_function = lambda_.Function(
            self,
            "RouterFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.lambda_handler",
            code=lambda_.Code.from_asset(
                "lambda/router",
                bundling={
                    "image": lambda_.Runtime.PYTHON_3_12.bundling_image,
                    "command": [
                        "bash", "-c",
                        "pip install -r requirements.txt -t /asset-output && "
                        "cp -r . /asset-output",
                    ],
                },
            ),
            timeout=Duration.seconds(60),
            memory_size=512,
            vpc=self.vpc,
            vpc_subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
            ),
            security_groups=[self.lambda_security_group],
            environment={
                "DB_SECRET_ARN": self.db_cluster.secret.secret_arn,
                "DB_ENDPOINT": self.db_cluster.cluster_endpoint.hostname,
                "DB_NAME": "cachedb",
                "SIMILARITY_THRESHOLD": "0.95",
            },
        )

        self.db_cluster.secret.grant_read(self.router_function)

        self.router_function.add_to_role_policy(
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel"],
                resources=["*"],
            )
        )

        # ---- Setup Lambda (one-time schema migration) -----------------------

        self.setup_function = lambda_.Function(
            self,
            "SetupFunction",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="handler.lambda_handler",
            code=lambda_.Code.from_asset(
                "lambda/setup",
                bundling={
                    "image": lambda_.Runtime.PYTHON_3_12.bundling_image,
                    "command": [
                        "bash", "-c",
                        "pip install -r requirements.txt -t /asset-output && "
                        "cp -r . /asset-output",
                    ],
                },
            ),
            timeout=Duration.seconds(60),
            memory_size=256,
            vpc=self.vpc,
            vpc_subnets=ec2.SubnetSelection(
                subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
            ),
            security_groups=[self.lambda_security_group],
            environment={
                "DB_SECRET_ARN": self.db_cluster.secret.secret_arn,
                "DB_ENDPOINT": self.db_cluster.cluster_endpoint.hostname,
                "DB_NAME": "cachedb",
            },
        )

        self.db_cluster.secret.grant_read(self.setup_function)

        # ---- API Gateway ----------------------------------------------------

        self.api = apigw.LambdaRestApi(
            self,
            "CacheApi",
            handler=self.router_function,
            proxy=True,
            deploy_options=apigw.StageOptions(
                stage_name="demo",
            ),
        )

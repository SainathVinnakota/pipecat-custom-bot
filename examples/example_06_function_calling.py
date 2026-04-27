"""
Example 6: Function Calling - All Three Approaches

This example demonstrates the three different ways to implement function calling:
1. Standard Schema (FunctionSchema) - Recommended for production
2. Direct Functions - Fastest for development
3. Provider-Specific Formats - Advanced use cases

Run: uv run examples/example_06_function_calling.py --transport webrtc

Try saying:
- "What's 25 times 4?"
- "Calculate 100 divided by 5"
- "What's the weather in San Francisco?"
- "Get weather for London in fahrenheit"
"""

import os
from dotenv import load_dotenv
from loguru import logger

from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.runner.utils import create_transport
from pipecat.runner.types import RunnerArguments
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import TransportParams
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

# Function calling imports
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.services.llm_service import FunctionCallParams

load_dotenv()


# ============================================================================
# APPROACH 1: STANDARD SCHEMA (Recommended)
# ============================================================================

def setup_standard_schema():
    """Using FunctionSchema - portable across all LLM providers."""
    
    calculator = FunctionSchema(
        name="calculate",
        description="Perform basic math: add, subtract, multiply, divide",
        properties={
            "expression": {
                "type": "string",
                "description": "Math expression like '2 + 2' or '10 * 5'",
            },
        },
        required=["expression"]
    )
    
    return ToolsSchema(standard_tools=[calculator])


# ============================================================================
# APPROACH 2: DIRECT FUNCTIONS (Fastest)
# ============================================================================

def setup_direct_functions():
    """Using Direct Functions - Pipecat auto-configures from function signature."""
    
    async def calculate(params: FunctionCallParams, expression: str):
        """Perform basic arithmetic calculations.
        
        Args:
            expression: Math expression like "2 + 2" or "10 * 5".
        """
        try:
            result = eval(expression, {"__builtins__": {}}, {})
            await params.result_callback({
                "expression": expression,
                "result": str(result)
            })
        except Exception as e:
            await params.result_callback({
                "error": f"Invalid expression: {str(e)}"
            })
    
    return ToolsSchema(standard_tools=[calculate])


# ============================================================================
# APPROACH 3: PROVIDER-SPECIFIC (OpenAI example)
# ============================================================================

def setup_provider_specific():
    """Using OpenAI's native format - provider-specific."""
    
    from openai.types.chat import ChatCompletionToolParam
    
    tools = [
        ChatCompletionToolParam(
            type="function",
            function={
                "name": "calculate",
                "description": "Perform basic math calculations",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "expression": {
                            "type": "string",
                            "description": "Math expression like '2 + 2'",
                        },
                    },
                    "required": ["expression"],
                },
            },
        )
    ]
    
    return tools  # Note: This would need special handling in context


# ============================================================================
# FUNCTION HANDLERS
# ============================================================================

async def handle_calculate(params: FunctionCallParams):
    """Handler executed when LLM calls calculate function."""
    expression = params.arguments.get("expression", "")
    try:
        result = eval(expression, {"__builtins__": {}}, {})
        await params.result_callback({
            "expression": expression,
            "result": str(result),
            "success": True
        })
        logger.info(f"✓ Calculated: {expression} = {result}")
    except Exception as e:
        await params.result_callback({
            "error": str(e),
            "success": False
        })
        logger.error(f"✗ Calculation failed: {e}")


# ============================================================================
# BOT SETUP
# ============================================================================

async def run_function_calling_bot(transport, runner_args: RunnerArguments):
    """Main bot with function calling enabled."""
    
    logger.info("Setting up function calling bot...")
    
    # Services
    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))
    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        voice_id="71a7ad14-091c-4e8e-a314-022ece01c121",
    )
    llm = OpenAILLMService(api_key=os.getenv("OPENAI_API_KEY"))
    
    # Choose your approach (uncomment one):
    # APPROACH 1: Standard Schema (Recommended)
    tools = setup_standard_schema()
    
    # APPROACH 2: Direct Functions (Uncomment to try)
    # tools = setup_direct_functions()
    
    # Register the handler (needed for Approach 1)
    llm.register_function("calculate", handle_calculate, cancel_on_interruption=True)
    
    # Context with tools
    messages = [{
        "role": "system",
        "content": """You are a helpful assistant that can perform calculations.
When the user asks for a calculation, use the calculate function and explain the result clearly.""",
    }]
    
    context = LLMContext(messages=messages, tools=tools)
    context_aggregator = LLMContextAggregatorPair(context)
    
    # RTVI Processor
    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))
    
    # Pipeline
    pipeline = Pipeline([
        transport.input(),
        rtvi,
        stt,
        context_aggregator.user(),
        llm,
        tts,
        transport.output(),
        context_aggregator.assistant(),
    ])
    
    # Task
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[RTVIObserver(rtvi)],
    )
    
    # Event handlers
    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected - Function calling enabled!")
        messages.append({"role": "system", "content": "Greet the user and mention you can help with calculations."})
        await task.queue_frames([LLMRunFrame()])
    
    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()
    
    # Run
    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)
    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Entry point."""
    
    transport_params = {
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
            turn_analyzer=LocalSmartTurnAnalyzerV3(),
        ),
    }
    
    transport = await create_transport(runner_args, transport_params)
    await run_function_calling_bot(transport, runner_args)


if __name__ == "__main__":
    print("=" * 70)
    print("Example 6: Function Calling - All Three Approaches")
    print("=" * 70)
    print("\nThis example demonstrates:")
    print("  1. Standard Schema (FunctionSchema) - Recommended")
    print("  2. Direct Functions - Fastest to develop")
    print("  3. Provider-Specific Formats - Advanced")
    print("\nTry saying:")
    print("  - 'What's 25 times 4?'")
    print("  - 'Calculate 100 divided by 5'")
    print("  - 'What is 15 plus 23?'")
    print("\nTo run:")
    print("  uv run examples/example_06_function_calling.py --transport webrtc")
    print("=" * 70)
    
    from pipecat.runner.run import main
    main()


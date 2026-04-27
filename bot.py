"""Pipecat Quickstart Example.

The example runs a simple voice AI bot that you can connect to using your
browser and speak with it. You can also deploy this bot to Pipecat Cloud.

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)

Run the bot using::

    uv run bot.py
"""

import os

import httpx
from dotenv import load_dotenv
from loguru import logger

print("Starting Pipecat bot...")
print("Loading models and imports (20 seconds, first run only)\n")

logger.info("Loading Local Smart Turn Analyzer V3...")
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

logger.info("[OK] Local Smart Turn Analyzer V3 loaded")
logger.info("Loading Silero VAD model...")
from pipecat.audio.vad.silero import SileroVADAnalyzer

logger.info("[OK] Silero VAD model loaded")

from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import LLMRunFrame

logger.info("Loading pipeline components...")
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport, TransportParams

# Function calling imports
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.services.llm_service import FunctionCallParams

# Daily transport is only available on Linux/macOS (daily-python doesn't support Windows)
try:
    from pipecat.transports.daily.transport import DailyParams
    DAILY_AVAILABLE = True
except (ImportError, Exception):
    DAILY_AVAILABLE = False
    logger.info("Daily transport not available (Windows or daily-python not installed)")

logger.info("[OK] All components loaded successfully!")

load_dotenv(override=True)


# ============================================================================
# FUNCTION CALLING SETUP
# ============================================================================

# Example 1: Using Standard Schema (Recommended for production)
def setup_functions_standard_schema():
    """Define functions using Standard Schema - works with any LLM provider."""

    # Calculator function
    calculator_function = FunctionSchema(
        name="calculate",
        description="Perform basic arithmetic calculations (add, subtract, multiply, divide)",
        properties={
            "expression": {
                "type": "string",
                "description": "The mathematical expression to evaluate, e.g. '2 + 2', '10 * 5', '100 / 4'",
            },
        },
        required=["expression"]
    )

    # Weather function (mock/demo)
    weather_function = FunctionSchema(
        name="get_current_weather",
        description="Get the current weather conditions for a location",
        properties={
            "location": {
                "type": "string",
                "description": "The city and state or city and country, e.g. 'San Francisco, CA' or 'London, UK'",
            },
            "unit": {
                "type": "string",
                "enum": ["celsius", "fahrenheit"],
                "description": "The temperature unit to use",
                "default": "celsius",
            },
        },
        required=["location"]
    )

    return ToolsSchema(standard_tools=[calculator_function, weather_function])


# Example 2: Using Direct Functions (Faster to develop)
def setup_functions_direct():
    """Define functions using Direct Functions - auto-configures from function signature."""

    async def calculate(params: FunctionCallParams, expression: str):
        """Perform basic arithmetic calculations.

        Args:
            expression: The mathematical expression to evaluate, e.g. "2 + 2", "10 * 5".
        """
        try:
            # Evaluate the expression safely (basic operations only)
            result = eval(expression, {"__builtins__": {}}, {})
            await params.result_callback({
                "expression": expression,
                "result": str(result),
                "success": True
            })
        except Exception as e:
            await params.result_callback({
                "expression": expression,
                "error": str(e),
                "success": False
            })

    async def get_current_weather(params: FunctionCallParams, location: str, unit: str = "celsius"):
        """Get the current weather conditions.

        Args:
            location: The city and state, e.g. "San Francisco, CA".
            unit: The temperature unit. Must be "celsius" or "fahrenheit". Defaults to celsius.
        """
        api_key = os.getenv("OPENWEATHER_API_KEY")
        base_url = "https://api.openweathermap.org/data/2.5/weather"

        # Convert unit to OpenWeatherMap format
        units = "metric" if unit == "celsius" else "imperial"

        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    base_url,
                    params={
                        "q": location,
                        "appid": api_key,
                        "units": units
                    },
                    timeout=10.0
                )

                if response.status_code == 200:
                    data = response.json()
                    weather_result = {
                        "location": f"{data['name']}, {data.get('sys', {}).get('country', '')}",
                        "temperature": round(data['main']['temp']),
                        "unit": unit,
                        "conditions": data['weather'][0]['description'].capitalize(),
                        "humidity": f"{data['main']['humidity']}%",
                        "wind_speed": f"{round(data['wind']['speed'])} {'km/h' if unit == 'celsius' else 'mph'}",
                        "feels_like": round(data['main']['feels_like']),
                        "pressure": f"{data['main']['pressure']} hPa"
                    }
                    await params.result_callback(weather_result)
                else:
                    error_msg = f"Could not fetch weather for {location}"
                    if response.status_code == 404:
                        error_msg = f"Location '{location}' not found. Please check the city name."
                    elif response.status_code == 401:
                        error_msg = "Invalid API key for weather service."
                    await params.result_callback({"error": error_msg, "success": False})
        except httpx.TimeoutException:
            await params.result_callback({
                "error": "Weather service timeout. Please try again later.",
                "success": False
            })
        except Exception as e:
            await params.result_callback({
                "error": f"Failed to fetch weather: {str(e)}",
                "success": False
            })

    return ToolsSchema(standard_tools=[calculate, get_current_weather])


# Function handlers - executed when LLM calls the functions
async def handle_calculate(params: FunctionCallParams):
    """Handler for calculate function call."""
    try:
        expression = params.arguments.get("expression", "")
        # Evaluate safely (basic operations only)
        result = eval(expression, {"__builtins__": {}}, {})
        await params.result_callback({
            "expression": expression,
            "result": str(result),
            "success": True
        })
        logger.info(f"Calculated: {expression} = {result}")
    except Exception as e:
        await params.result_callback({
            "expression": params.arguments.get("expression", ""),
            "error": str(e),
            "success": False
        })
        logger.error(f"Calculation error: {e}")


async def handle_weather(params: FunctionCallParams):
    """Handler for get_current_weather function call - uses OpenWeatherMap API."""
    location = params.arguments.get("location", "Unknown")
    unit = params.arguments.get("unit", "celsius")

    api_key = os.getenv("OPENWEATHER_API_KEY")
    base_url = "https://api.openweathermap.org/data/2.5/weather"

    # Convert unit to OpenWeatherMap format
    units = "metric" if unit == "celsius" else "imperial"

    logger.info(f"Weather requested for: {location} in {unit}")

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                base_url,
                params={
                    "q": location,
                    "appid": api_key,
                    "units": units
                },
                timeout=10.0
            )

            if response.status_code == 200:
                data = response.json()
                weather_result = {
                    "location": f"{data['name']}, {data.get('sys', {}).get('country', '')}",
                    "temperature": round(data['main']['temp']),
                    "unit": unit,
                    "conditions": data['weather'][0]['description'].capitalize(),
                    "humidity": f"{data['main']['humidity']}%",
                    "wind_speed": f"{round(data['wind']['speed'])} {'km/h' if unit == 'celsius' else 'mph'}",
                    "feels_like": round(data['main']['feels_like']),
                    "pressure": f"{data['main']['pressure']} hPa"
                }
                await params.result_callback(weather_result)
                logger.info(f"✓ Weather fetched successfully: {weather_result['temperature']}°{unit[0].upper()}, {weather_result['conditions']}")
            else:
                error_msg = f"Could not fetch weather for {location}"
                if response.status_code == 404:
                    error_msg = f"Location '{location}' not found. Please check the city name."
                elif response.status_code == 401:
                    error_msg = "Invalid API key for weather service."
                logger.error(f"✗ Weather API error ({response.status_code}): {error_msg}")
                await params.result_callback({"error": error_msg, "success": False})

    except httpx.TimeoutException:
        error_msg = "Weather service timeout. Please try again later."
        logger.error(f"✗ {error_msg}")
        await params.result_callback({
            "error": error_msg,
            "success": False
        })
    except Exception as e:
        error_msg = f"Failed to fetch weather: {str(e)}"
        logger.error(f"✗ {error_msg}")
        await params.result_callback({
            "error": error_msg,
            "success": False
        })


# ============================================================================
# MAIN BOT FUNCTION
# ============================================================================

async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    logger.info(f"Starting bot")

    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))

    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        voice_id="71a7ad14-091c-4e8e-a314-022ece01c121",  # British Reading Lady
    )

    llm = OpenAILLMService(api_key=os.getenv("OPENAI_API_KEY"))

    # Setup function calling
    # Option 1: Use Standard Schema (Recommended)
    # tools = setup_functions_standard_schema()

    # Option 2: Use Direct Functions (Uncomment to try this approach)
    tools = setup_functions_direct()

    # Register function handlers with the LLM service
    llm.register_function("calculate", handle_calculate, cancel_on_interruption=True)
    llm.register_function("get_current_weather", handle_weather, cancel_on_interruption=True)

    messages = [
        {
            "role": "system",
            "content": """You are a friendly AI assistant with the ability to:
- Perform calculations (use the calculate function)
- Get weather information (use the get_current_weather function)

Respond naturally and keep your answers conversational. When using functions, explain what you're doing in a friendly way.""",
        },
    ]

    # Create context with tools included
    context = LLMContext(messages=messages, tools=tools)
    context_aggregator = LLMContextAggregatorPair(context)

    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    pipeline = Pipeline(
        [
            transport.input(),  # Transport user input
            rtvi,  # RTVI processor
            stt,
            context_aggregator.user(),  # User responses
            llm,  # LLM
            tts,  # TTS
            transport.output(),  # Transport bot output
            context_aggregator.assistant(),  # Assistant spoken responses
        ]
    )

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[RTVIObserver(rtvi)],
    )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info(f"Client connected")
        # Kick off the conversation.
        messages.append({"role": "system", "content": "Say hello and briefly introduce yourself."})
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info(f"Client disconnected")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)

    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Main bot entry point for the bot starter."""

    transport_params = {}

    # Only add Daily transport if available (not on Windows)
    if DAILY_AVAILABLE:
        transport_params["daily"] = lambda: DailyParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
            turn_analyzer=LocalSmartTurnAnalyzerV3(),
        )

    # WebRTC transport works on all platforms
    transport_params["webrtc"] = lambda: TransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
        turn_analyzer=LocalSmartTurnAnalyzerV3(),
    )

    transport = await create_transport(runner_args, transport_params)

    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()

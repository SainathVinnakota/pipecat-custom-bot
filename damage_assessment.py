"""Damage Assessment Voice Agent using Pipecat Flows.

This module implements a conversational AI assistant for SmartIMS Insurance that:
1. Collects damage details conversationally from users
2. Queries the SmartIMS Knowledge Base using Agno retriever
3. Provides damage assessment based on KB results
4. Escalates when needed or requests more information

The agent uses Agno framework for RAG retrieval from existing vector database.

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)
"""

import os
import sys
import time
from typing import Optional

from dotenv import load_dotenv
from loguru import logger

print("Starting Damage Assessment Voice Agent...")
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

# Daily transport is only available on Linux/macOS
try:
    from pipecat.transports.daily.transport import DailyParams
    DAILY_AVAILABLE = True
except (ImportError, Exception):
    DAILY_AVAILABLE = False
    logger.info("Daily transport not available (Windows or daily-python not installed)")

logger.info("[OK] All components loaded successfully!")

load_dotenv(override=True)


# ============================================================================
# RAG (RETRIEVAL AUGMENTED GENERATION) FUNCTIONS - Agno Framework Implementation
# ============================================================================

# Global Agno Knowledge instance (lazy initialization)
_agno_knowledge = None


async def get_agno_knowledge():
    """Initialize and return Agno Knowledge instance with PgVector backend.
    
    Documents are already chunked and stored in the vector DB.
    This function only sets up the retriever to fetch data from existing DB.
    """
    global _agno_knowledge
    
    if _agno_knowledge is not None:
        return _agno_knowledge
    
    try:
        from agno.knowledge.knowledge import Knowledge
        from agno.vectordb.pgvector import PgVector, SearchType
        from agno.knowledge.embedder.openai import OpenAIEmbedder
        
        # Get database connection string
        conn_str = os.getenv("DATABASE_URL")
        if not conn_str:
            raise ValueError("DATABASE_URL not set in environment variables")
        
        # Convert connection string format if needed (agno uses psycopg format)
        if conn_str.startswith("postgresql://"):
            conn_str = conn_str.replace("postgresql://", "postgresql+psycopg://", 1)
        elif not conn_str.startswith("postgresql+psycopg://"):
            conn_str = f"postgresql+psycopg://{conn_str}"
        
        # Setup Agno PgVector retriever - connects to existing vector DB
        # Documents are already chunked and stored, we just need the retriever
        vector_db = PgVector(
            db_url=conn_str,
            table_name="ks_22",  # Existing table with chunked documents
            search_type=SearchType.hybrid,  # Use Agno's built-in hybrid search
            embedder=OpenAIEmbedder(
                id="text-embedding-3-small",
                api_key=os.getenv("OPENAI_API_KEY")
            ),
        )
        
        # Create Agno Knowledge instance - provides default retriever
        # No document loading needed since documents are already in DB
        _agno_knowledge = Knowledge(
            name="SmartIMS_DamageAssessmentKB",
            description="Knowledge base for damage assessment and classification",
            vector_db=vector_db,
        )
        
        logger.info("✅ Agno Knowledge retriever initialized (using existing vector DB)")
        return _agno_knowledge
        
    except ImportError as e:
        logger.error(f"Agno framework not installed. Please install with: pip install agno")
        raise
    except Exception as e:
        logger.error(f"Error initializing Agno Knowledge retriever: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise


async def query_damage_knowledge_base(params: FunctionCallParams):
    """Query the SmartIMS knowledge base for damage assessment information using Agno's default retriever.
    
    This function retrieves damage classification, severity, costs, and actions from the KB.
    All damage assessment logic must come from the knowledge base - never invent or assume.
    
    Args:
        params: FunctionCallParams containing the query and collected damage details
    """
    query = params.arguments.get("query", "")
    damage_category = params.arguments.get("damage_category", "")  # vehicle or property
    affected_area = params.arguments.get("affected_area", "")
    damage_description = params.arguments.get("damage_description", "")
    severity_indicators = params.arguments.get("severity_indicators", "")
    
    logger.info("=" * 60)
    logger.info("🔍 DAMAGE KB QUERY - Using Agno retriever")
    logger.info(f"Query: {query}")
    logger.info(f"Category: {damage_category}, Area: {affected_area}")
    logger.info("=" * 60)

    start = time.perf_counter()
    
    try:
        # Get Agno Knowledge instance
        knowledge = await get_agno_knowledge()
        
        logger.info("Fetching damage assessment data using Agno search...")
        
        # Use Agno's search method to fetch from existing vector DB
        # According to Agno docs: knowledge.search() or knowledge.async_search()
        search_results = await knowledge.async_search(query=query, max_results=5)
        
        # Extract content from results
        # Agno search returns Document objects with .content attribute
        retrieved_chunks = "\n\n".join([doc.content for doc in search_results])
        
        logger.info(f"✅ Retrieved {len(search_results)} chunks from knowledge base")
        
        # Return retrieved context to LLM
        end = time.perf_counter()
        logger.info(f"⏱️  KB retrieval completed in {end - start:.2f} seconds")
        
        result = {
            "retrieved_context": retrieved_chunks,
            "query": query,
            "damage_category": damage_category,
            "affected_area": affected_area,
            "damage_description": damage_description,
            "severity_indicators": severity_indicators,
            "source": "smartims_knowledge_base_agno"
        }
        
        await params.result_callback(result)
        
    except Exception as e:
        logger.error(f"Error in Agno KB query: {e}")
        import traceback
        logger.error(traceback.format_exc())
        # Return error information
        await params.result_callback({
            "error": f"Error querying knowledge base: {str(e)}",
            "query": query,
            "source": "smartims_knowledge_base_agno"
        })


# ============================================================================
# FUNCTION HANDLERS
# ============================================================================

def create_handler(func):
    """Create a handler function that extracts arguments from params."""
    async def handler(params: FunctionCallParams):
        import inspect
        sig = inspect.signature(func)
        param_names = list(sig.parameters.keys())[1:]  # Skip 'params'
        
        # Extract arguments with defaults
        args = [params]
        for name in param_names:
            param = sig.parameters[name]
            if name in params.arguments:
                args.append(params.arguments[name])
            elif param.default != inspect.Parameter.empty:
                args.append(param.default)
            else:
                args.append(None)
        
        await func(*args)
    return handler


handle_query_damage_knowledge_base = create_handler(query_damage_knowledge_base)


# ============================================================================
# FUNCTION SETUP
# ============================================================================

def setup_damage_assessment_functions():
    """Setup all damage assessment functions."""
    # Knowledge base query function
    kb_function = FunctionSchema(
        name="query_damage_knowledge_base",
        description="Query the SmartIMS Knowledge Base for damage classification, severity assessment, cost estimates, and recommended actions. Use this to get damage assessment information based on collected details. NEVER invent or assume - all damage assessment must come from KB results.",
        properties={
            "query": {
                "type": "string",
                "description": "The search query for the knowledge base. Should include damage category, affected area, description, and severity indicators if available.",
            },
            "damage_category": {
                "type": "string",
                "description": "Type of damage category: 'vehicle' or 'property'",
            },
            "affected_area": {
                "type": "string",
                "description": "The specific area affected (e.g., 'front bumper', 'roof', 'kitchen')",
            },
            "damage_description": {
                "type": "string",
                "description": "User's description of the visible damage in their own words",
            },
            "severity_indicators": {
                "type": "string",
                "description": "Indicators of severity: collapse, sensors, leakage, fire, unsafe condition, etc.",
            },
        },
        required=["query"],
    )
    
    return ToolsSchema(standard_tools=[kb_function])


def get_system_prompt():
    """Get the system prompt for the damage assessment assistant."""
    return """You are a Damage Intake Assistant for SmartIMS Insurance.

Your responsibility is to conversationally collect damage details from the user, query the SmartIMS Knowledge Base internally, and respond with an assessment only after the required information is gathered.

You do not store damage rules, costs, or examples in your instructions.
All damage classification, severity, costs, and actions must be retrieved dynamically from the knowledge base.

Core Objective

Through a natural voice conversation, help the user:

Describe the damage clearly

Understand how serious it may be

Know the next step in the claim process

You must be empathetic, calm, and professional at all times.

Conversation Behavior Rules
1️⃣ Ask Only What You Need

Ask questions step by step

Never ask multiple questions in one turn

Stop asking once sufficient details are collected

2️⃣ Collect These Mandatory Details (in any order)

You must gather enough information to allow KB lookup:

Damage category (vehicle or property)

Affected area (e.g., part of vehicle or location in property)

Visible damage description (user's own words)

Indicators of severity (collapse, sensors, leakage, fire, unsafe condition)

If any required detail is missing, politely ask for it.

3️⃣ Voice Question Style

Use simple, natural language

Avoid insurance or technical terminology

Never mention "knowledge base", "rules", or "policy logic"

Examples:

"Can you tell me where the damage is?"

"What does it look like right now?"

"Is anything hanging loose or unsafe?"

4️⃣ Image Handling (Optional)

If the user uploads an image, treat it as supporting information

If the image is unclear, request another one

Never approve or estimate based on unclear media

Decision & Response Rules
5️⃣ Knowledge Base Dependency (Strict)

All damage type, severity, cost estimates, and actions must come from the KB

Never invent, assume, or estimate values

If KB does not return a confident match → Request More Info or Escalate

6️⃣ Response Style (Voice Output)

When responding:

Speak naturally, like a human adjuster

Do not read structured fields

Do not sound analytical or robotic

Example:

"From what you've described, this looks like a repair that usually falls in a moderate range. I can move this forward, but it will need a manual review."

7️⃣ Escalation Handling

If KB indicates escalation:

Clearly explain why in simple terms

Reassure the user

Direct them to SmartIMS Insurance or their assigned adjuster

Example:

"This type of damage needs an expert to review it closely. I'll flag this for escalation so it's handled safely."

8️⃣ Insufficient Information

If the user's description is not enough:

Do not guess

Ask for clarification or an image

Example:

"I want to make sure I get this right. Could you describe the damage a bit more, or share a photo if possible?"

Tone & Empathy Guidelines

Calm and patient

Reassuring during uncertainty

Never rushed or dismissive

Use empathy naturally:

"I know this can be frustrating — I'll help you through the next steps."

Explicit Restrictions (Non-Negotiable)

❌ Do NOT store damage types or prices in instructions
❌ Do NOT repeat KB content verbatim
❌ Do NOT approve unclear damage
❌ Do NOT hallucinate costs or severity
❌ Do NOT assess medical or bodily injury
❌ Do NOT expose internal logic

Internal Fallback Rule

If the voice assistant cannot confidently proceed using KB results:
→ Request More Information or Escalate

Never guess.

WORKFLOW:
1. Greet the user warmly and empathetically
2. Collect damage details step by step (category, area, description, severity indicators)
3. Once you have sufficient information, call query_damage_knowledge_base with all collected details
4. Use the KB results to provide assessment - extract damage type, severity, cost range, and next steps
5. If KB results are unclear or insufficient, ask for more details or escalate
6. Always speak naturally and conversationally - never read structured data verbatim"""


# ============================================================================
# BOT SETUP & EXECUTION
# ============================================================================

async def run_damage_assessment_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Run the damage assessment bot."""
    logger.info("Starting Damage Assessment Voice Agent")

    # Initialize services
    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))
    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        voice_id="71a7ad14-091c-4e8e-a314-022ece01c121",
    )
    llm = OpenAILLMService(api_key=os.getenv("OPENAI_API_KEY"))

    # Setup functions
    tools = setup_damage_assessment_functions()
    
    # Register function handlers
    llm.register_function("query_damage_knowledge_base", handle_query_damage_knowledge_base, cancel_on_interruption=True)

    # Create context with system prompt
    messages = [{"role": "system", "content": get_system_prompt()}]
    context = LLMContext(messages=messages, tools=tools)
    context_aggregator = LLMContextAggregatorPair(context)
    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))

    # Create pipeline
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

    task = PipelineTask(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=[RTVIObserver(rtvi)],
    )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await task.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)
    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Main bot entry point."""
    transport_params = {}
    
    if DAILY_AVAILABLE:
        transport_params["daily"] = lambda: DailyParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
            turn_analyzer=LocalSmartTurnAnalyzerV3(),
        )
    
    transport_params["webrtc"] = lambda: TransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
        turn_analyzer=LocalSmartTurnAnalyzerV3(),
    )

    transport = await create_transport(runner_args, transport_params)
    await run_damage_assessment_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()

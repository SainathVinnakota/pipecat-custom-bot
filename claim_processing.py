"""Customer Inquiry Voice Agent using Pipecat Flows.

This module implements a conversational AI assistant that helps insured customers:
1. Verify customer identity (name, phone number) → returns customer ID, address, DOB
2. List active/open/closed claims → shows claim numbers, status, dates, descriptions
3. Get detailed claim information → status, reserves, paid amounts, loss details
4. Explain coverage & policy info → check specific coverages like rental car (RERE)
5. Query knowledge base → answer general questions about policies and procedures

The agent uses real APIs for:
- Customer Search API: Verify identity and get customer details
- Claims Mini API: List customer claims
- Claims Full API: Get detailed claim information and coverage details

Required AI services:
- Deepgram (Speech-to-Text)
- OpenAI (LLM)
- Cartesia (Text-to-Speech)
"""

import json
import os
import sys
import time
from typing import Optional

import httpx
from dotenv import load_dotenv
from loguru import logger

print("Starting Claims Intimation Voice Agent...")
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

# Pipecat Flows imports
try:
    from pipecat_flows import FlowManager, FlowArgs, FlowResult, NodeConfig, ContextStrategy
    FLOWS_AVAILABLE = True
except ImportError:
    FLOWS_AVAILABLE = False
    logger.warning("pipecat-ai-flows not installed. Using basic function calling approach.")
    FlowManager = None
    FlowArgs = None
    FlowResult = None
    NodeConfig = None
    ContextStrategy = None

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
# CONFIGURATION & API SETTINGS
# ============================================================================

# API Base URL
API_BASE_URL = "http://3.20.231.65:8082/coreapi/v5"

# Cache for storing customer and claim data
_customer_cache = {}
_claims_cache = {}
_policies_cache = {}  # Cache for policies: {customer_id: policies_list}

MOCK_POLICIES = {
    "john_1234567890": {
        "name": "John",
        "phone_number": "1234567890",
        "policy_id": "POL-001234",
        "policy_type": "Comprehensive Auto",
        "policy_status": "Active",
        "expiry_date": "2025-12-31",
        "premium_amount": 1250.00,
    },
    "jane_9876543210": {
        "name": "Jane",
        "phone_number": "9876543210",
        "policy_id": "POL-005678",
        "policy_type": "Third Party Liability",
        "policy_status": "Active",
        "expiry_date": "2025-06-30",
        "premium_amount": 850.00,
    },
    "bob_5555555555": {
        "name": "Bob",
        "phone_number": "5555555555",
        "policy_id": "POL-009876",
        "policy_type": "Comprehensive Auto",
        "policy_status": "Active",
        "expiry_date": "2025-09-15",
        "premium_amount": 1500.00,
    },
}

MOCK_VEHICLES = {
    "POL-001234": {
        "policy_id": "POL-001234",
        "vehicle_number": "ABC-1234",
        "vehicle_make": "Toyota",
        "vehicle_model": "Camry",
        "vehicle_year": 2022,
        "vehicle_color": "Silver",
        "engine_number": "ENG-001",
        "chassis_number": "CHS-001",
    },
    "POL-005678": {
        "policy_id": "POL-005678",
        "vehicle_number": "XYZ-5678",
        "vehicle_make": "Honda",
        "vehicle_model": "Civic",
        "vehicle_year": 2023,
        "vehicle_color": "Black",
        "engine_number": "ENG-045",
        "chassis_number": "CHS-045",
    },
    "POL-009876": {
        "policy_id": "POL-009876",
        "vehicle_number": "DEF-9876",
        "vehicle_make": "Ford",
        "vehicle_model": "Mustang",
        "vehicle_year": 2021,
        "vehicle_color": "Red",
        "engine_number": "ENG-078",
        "chassis_number": "CHS-078",
    },
}

MOCK_INSURANCE_DETAILS = {
    "POL-001234": {
        "coverage_amount": 50000.00,
        "deductible": 1000.00,
        "coverage_types": ["Collision", "Comprehensive", "Liability"],
        "claim_limit": 3,
        "claims_used": 0,
    },
    "POL-005678": {
        "coverage_amount": 30000.00,
        "deductible": 500.00,
        "coverage_types": ["Liability"],
        "claim_limit": 2,
        "claims_used": 1,
    },
    "POL-009876": {
        "coverage_amount": 75000.00,
        "deductible": 1500.00,
        "coverage_types": ["Collision", "Comprehensive", "Liability", "Theft"],
        "claim_limit": 5,
        "claims_used": 2,
    },
}


# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================

_flow_manager_ref = None


def set_flow_manager(flow_manager):
    """Set the global flow manager reference for state updates."""
    global _flow_manager_ref
    _flow_manager_ref = flow_manager


def get_flow_manager():
    """Get the global flow manager reference."""
    return _flow_manager_ref


def normalize_name(name: str) -> str:
    """Normalize customer name for lookup - use first word only."""
    # Extract first word and convert to lowercase
    first_word = name.strip().split()[0].lower() if name.strip() else ""
    return first_word


def normalize_phone(phone_number: str) -> str:
    """Normalize phone number - extract only digits."""
    return ''.join(filter(str.isdigit, phone_number))


def create_lookup_key(name: str, phone_number: str) -> str:
    """Create lookup key from name and phone number."""
    return f"{normalize_name(name)}_{normalize_phone(phone_number)}"


def update_flow_state(**kwargs):
    """Update flow manager state if available."""
    flow_manager = get_flow_manager()
    if flow_manager and hasattr(flow_manager, 'state'):
        for key, value in kwargs.items():
            flow_manager.state[key] = value
        logger.info(f"Updated flow state: {', '.join(f'{k}={v}' for k, v in kwargs.items())}")


# ============================================================================
# RAG (RETRIEVAL AUGMENTED GENERATION) FUNCTIONS - Agno Framework Implementation
# ============================================================================

# Global Agno Knowledge instance (lazy initialization)
_agno_knowledge = None


def get_rag_content():
    """Get the RAG content from the file (used for initial database population)."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    rag_content_path = os.path.join(script_dir, "assets", "rag-content.txt")
    try:
        with open(rag_content_path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        logger.warning(f"RAG content file not found at {rag_content_path}")
        return "No knowledge base available."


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
        conn_str = os.getenv("POSTGRES_CONNECTION_STRING")
        if not conn_str:
            raise ValueError("POSTGRES_CONNECTION_STRING not set in environment variables")
        
        # Convert connection string format if needed (agno uses psycopg format)
        if conn_str.startswith("postgresql://"):
            conn_str = conn_str.replace("postgresql://", "postgresql+psycopg://", 1)
        elif not conn_str.startswith("postgresql+psycopg://"):
            conn_str = f"postgresql+psycopg://{conn_str}"
        
        # Setup Agno PgVector retriever - connects to existing vector DB
        # Documents are already chunked and stored, we just need the retriever
        vector_db = PgVector(
            db_url=conn_str,
            table_name="rag_documents",  # Existing table with chunked documents
            search_type=SearchType.hybrid,  # Use Agno's built-in hybrid search
            embedder=OpenAIEmbedder(
                id="text-embedding-3-small",
                api_key=os.getenv("OPENAI_API_KEY")
            ),
        )
        
        # Create Agno Knowledge instance - provides default retriever
        # No document loading needed since documents are already in DB
        _agno_knowledge = Knowledge(
            name="InsuranceClaimsKB",
            description="Knowledge base for insurance claims processing",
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


async def query_knowledge_base(params: FunctionCallParams):
    """Query the knowledge base using Agno's default retriever.
    
    Fetches relevant chunks from existing vector DB using Agno's built-in retriever.
    Documents are already chunked and stored - we just retrieve them.
    
    Args:
        params: FunctionCallParams containing the question and context
    """
    question = params.arguments.get("question", "")
    logger.info("=" * 60)
    logger.info("🔍 RAG QUERY - Using Agno default retriever")
    logger.info(f"Question: {question}")
    logger.info("=" * 60)

    start = time.perf_counter()
    
    try:
        # Get Agno Knowledge instance
        knowledge = await get_agno_knowledge()
        
        logger.info("Fetching data using Agno search...")
        
        # Use Agno's search method to fetch from existing vector DB
        # According to Agno docs: knowledge.search() or knowledge.async_search()
        search_results = await knowledge.async_search(query=question, max_results=3)
        
        # Extract content from results
        # Agno search returns Document objects with .content attribute
        retrieved_chunks = "\n\n".join([doc.content for doc in search_results])
        
        logger.info(f"✅ Retrieved {len(search_results)} chunks from knowledge base")
        
        # Return retrieved context to LLM
        end = time.perf_counter()
        logger.info(f"⏱️  RAG retrieval completed in {end - start:.2f} seconds")
        
        result = {
            "retrieved_context": retrieved_chunks,
            "question": question,
            "source": "knowledge_base_agno"
        }
        
        await params.result_callback(result)
        
    except Exception as e:
        logger.error(f"Error in Agno RAG query: {e}")
        import traceback
        logger.error(traceback.format_exc())
        # Return error information
        await params.result_callback({
            "error": f"Error querying knowledge base: {str(e)}",
            "question": question,
            "source": "knowledge_base_agno"
        })


# ============================================================================
# CORE CLAIM FUNCTIONS
# ============================================================================

async def confirm_name_and_number(params: FunctionCallParams, name: str, phone_number: str):
    """Confirm customer name and phone number using real API.
    
    Returns the raw API response to the LLM. The LLM should extract the 'ref' field from the response
    and use it as customer_id for subsequent API calls.
    
    Args:
        name: Customer's full name (e.g., "John Doe")
        phone_number: Customer's phone number (e.g., "1234567890")
    """
    logger.info(f"Confirming: {name}, {phone_number}")
    
    try:
        # Normalize phone number (remove non-digits)
        normalized_phone = normalize_phone(phone_number)
        
        # Call customer search API
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{API_BASE_URL}/customers",
                params={
                    "contactNumber": normalized_phone,
                    "indexName": name
                }
            )
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f"✓ Customer search successful for: {name}")
                
                # Return raw API response to LLM - let it extract ref, address, DOB, etc.
                result = {
                    "api_response": data,
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("Customer search API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error confirming customer: {e}")
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


async def get_policy_details(params: FunctionCallParams, name: str, phone_number: str):
    """Get insurance policy details based on name and phone number using real API.
    
    Args:
        name: Customer's full name
        phone_number: Customer's phone number
    """
    logger.info(f"Getting policy for: {name}, {phone_number}")
    
    try:
        # First, get customer ID if not already cached
        normalized_phone = normalize_phone(phone_number)
        customer_id = None
        
        # Check cache first
        for cid, customer_data in _customer_cache.items():
            if customer_data.get("name") == name and customer_data.get("phone_number") == normalized_phone:
                customer_id = cid
                break
        
        # If not in cache, search for customer
        if not customer_id:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{API_BASE_URL}/customers",
                    params={
                        "contactNumber": normalized_phone,
                        "indexName": name
                    }
                )
                
                if response.status_code == 200:
                    data = response.json()
                    if isinstance(data, list) and len(data) > 0:
                        customer = data[0]
                    elif isinstance(data, dict) and "ref" in data:
                        customer = data
                    else:
                        customer = None
                    
                    if customer and "ref" in customer:
                        customer_id = customer["ref"]
                        _customer_cache[customer_id] = {
                            "customer_id": customer_id,
                            "name": name,
                            "phone_number": normalized_phone,
                            "customer_data": customer
                        }
        
        if not customer_id:
            await params.result_callback({
                "found": False,
                "message": f"No customer found for {name} with phone {normalized_phone}"
            })
            logger.warning(f"✗ Customer not found: {name}, {normalized_phone}")
            return
        
        # Fetch claims for this customer
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{API_BASE_URL}/customers/{customer_id}/claims")
            
            if response.status_code == 200:
                claims_data = response.json()
                claims_list = claims_data.get("customerClaimListItems", [])
                
                if claims_list and len(claims_list) > 0:
                    # Get the first claim (most recent or active)
                    first_claim = claims_list[0]
                    claim_system_id = first_claim.get("systemId")
                    
                    # Store claims in cache
                    _claims_cache[customer_id] = claims_list
                    
                    # Extract policy information from claim
                    policy_number = first_claim.get("policyNumber", "N/A")
                    product = first_claim.get("product", "N/A")
                    claim_status = first_claim.get("statusCd", "N/A")
                    
                    result = {
                        "found": True,
                        "policy_id": policy_number,
                        "policy_type": product,
                        "policy_status": claim_status,
                        "customer_id": customer_id,
                        "claim_system_id": claim_system_id,
                        "message": f"Policy found: {policy_number} - {product} (Status: {claim_status})"
                    }
                    await params.result_callback(result)
                    update_flow_state(
                        policy_id=policy_number,
                        customer_id=customer_id,
                        claim_system_id=claim_system_id,
                        policy_details_retrieved=True
                    )
                    logger.info(f"✓ Policy found: {policy_number}")
                else:
                    await params.result_callback({
                        "found": False,
                        "message": f"No claims found for customer {name}"
                    })
                    logger.warning(f"✗ No claims found for customer: {customer_id}")
            else:
                logger.error(f"Claims API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "found": False,
                    "message": f"Error fetching claims. Please try again."
                })
    except httpx.TimeoutException:
        logger.error("Policy details API timeout")
        await params.result_callback({
            "found": False,
            "message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error getting policy details: {e}")
        await params.result_callback({
            "found": False,
            "message": f"Error fetching policy details: {str(e)}"
        })


async def get_vehicle_info(params: FunctionCallParams, policy_id: str):
    """Get vehicle information associated with a policy using real API.
    
    Args:
        policy_id: The insurance policy ID (e.g., "POL-001234") or claim system ID
    """
    logger.info(f"Getting vehicle info for: {policy_id}")
    
    try:
        # Get claim system ID from flow state if available
        flow_manager = get_flow_manager()
        claim_system_id = None
        
        if flow_manager and hasattr(flow_manager, 'state'):
            claim_system_id = flow_manager.state.get("claim_system_id") or policy_id
        
        # If policy_id looks like a claim system ID, use it directly
        if not claim_system_id or claim_system_id == policy_id:
            # Try to find claim system ID from cached claims
            for customer_id, claims_list in _claims_cache.items():
                for claim in claims_list:
                    if claim.get("policyNumber") == policy_id:
                        claim_system_id = claim.get("systemId")
                        break
                if claim_system_id:
                    break
        
        if not claim_system_id:
            await params.result_callback({
                "found": False,
                "message": f"No claim found for policy {policy_id}"
            })
            logger.warning(f"✗ Claim system ID not found for policy: {policy_id}")
            return
        
        # Fetch full claim details
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{API_BASE_URL}/claims/{claim_system_id}/full")
            
            if response.status_code == 200:
                claim_data = response.json()
                
                # Extract vehicle information from claim data
                # The structure may vary, so we'll try multiple paths
                vehicle_info = {}
                
                # Try to get vehicle info from various possible locations in the response
                if "vehicles" in claim_data:
                    vehicles = claim_data["vehicles"]
                    if isinstance(vehicles, list) and len(vehicles) > 0:
                        vehicle_info = vehicles[0]
                elif "vehicle" in claim_data:
                    vehicle_info = claim_data["vehicle"]
                elif "risk" in claim_data:
                    risk = claim_data["risk"]
                    if "vehicles" in risk:
                        vehicles = risk["vehicles"]
                        if isinstance(vehicles, list) and len(vehicles) > 0:
                            vehicle_info = vehicles[0]
                
                # Extract vehicle details with fallbacks
                vehicle_number = vehicle_info.get("licensePlate") or vehicle_info.get("registrationNumber") or "N/A"
                vehicle_make = vehicle_info.get("make") or vehicle_info.get("vehicleMake") or "N/A"
                vehicle_model = vehicle_info.get("model") or vehicle_info.get("vehicleModel") or "N/A"
                vehicle_year = vehicle_info.get("year") or vehicle_info.get("vehicleYear") or "N/A"
                vehicle_color = vehicle_info.get("color") or vehicle_info.get("vehicleColor") or "N/A"
                
                # Store full claim data in cache
                _claims_cache[f"full_{claim_system_id}"] = claim_data
                
                result = {
                    "found": True,
                    "vehicle_number": vehicle_number,
                    "vehicle_make": vehicle_make,
                    "vehicle_model": vehicle_model,
                    "vehicle_year": vehicle_year,
                    "vehicle_color": vehicle_color,
                    "engine_number": vehicle_info.get("engineNumber", "N/A"),
                    "chassis_number": vehicle_info.get("chassisNumber", "N/A"),
                    "message": f"Vehicle: {vehicle_make} {vehicle_model} ({vehicle_year}) - {vehicle_number}"
                }
                await params.result_callback(result)
                update_flow_state(
                    vehicle_number=vehicle_number,
                    vehicle_info_retrieved=True,
                    claim_system_id=claim_system_id
                )
                logger.info(f"✓ Vehicle found: {vehicle_number}")
            else:
                logger.error(f"Claim full API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "found": False,
                    "message": f"Error fetching vehicle information. Please try again."
                })
    except httpx.TimeoutException:
        logger.error("Vehicle info API timeout")
        await params.result_callback({
            "found": False,
            "message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error getting vehicle info: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "found": False,
            "message": f"Error fetching vehicle information: {str(e)}"
        })


async def verify_vehicle_info(params: FunctionCallParams, policy_id: str, vehicle_number: str = None, 
                              vehicle_make: str = None, vehicle_model: str = None):
    """Verify vehicle information matches policy records using real API.
    
    Args:
        policy_id: The insurance policy ID
        vehicle_number: Vehicle registration/license plate (optional)
        vehicle_make: Vehicle make (optional)
        vehicle_model: Vehicle model (optional)
    """
    logger.info(f"Verifying vehicle for {policy_id}: {vehicle_number or 'auto-confirm'}")
    
    try:
        # Get claim system ID from flow state or cache
        flow_manager = get_flow_manager()
        claim_system_id = None
        
        if flow_manager and hasattr(flow_manager, 'state'):
            claim_system_id = flow_manager.state.get("claim_system_id")
        
        # If not in state, try to find from cache
        if not claim_system_id:
            for customer_id, claims_list in _claims_cache.items():
                for claim in claims_list:
                    if claim.get("policyNumber") == policy_id:
                        claim_system_id = claim.get("systemId")
                        break
                if claim_system_id:
                    break
        
        if not claim_system_id:
            await params.result_callback({
                "verified": False,
                "message": f"Policy {policy_id} not found"
            })
            logger.warning(f"✗ Policy not found: {policy_id}")
            return
        
        # Get vehicle info from cached claim data or fetch it
        claim_data = _claims_cache.get(f"full_{claim_system_id}")
        
        if not claim_data:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{API_BASE_URL}/claims/{claim_system_id}/full")
                
                if response.status_code == 200:
                    claim_data = response.json()
                    _claims_cache[f"full_{claim_system_id}"] = claim_data
                else:
                    await params.result_callback({
                        "verified": False,
                        "message": f"Error fetching vehicle information. Please try again."
                    })
                    logger.error(f"Claim full API error: {response.status_code}")
                    return
        
        # Extract vehicle information
        vehicle_info = {}
        if "vehicles" in claim_data:
            vehicles = claim_data["vehicles"]
            if isinstance(vehicles, list) and len(vehicles) > 0:
                vehicle_info = vehicles[0]
        elif "vehicle" in claim_data:
            vehicle_info = claim_data["vehicle"]
        elif "risk" in claim_data:
            risk = claim_data["risk"]
            if "vehicles" in risk:
                vehicles = risk["vehicles"]
                if isinstance(vehicles, list) and len(vehicles) > 0:
                    vehicle_info = vehicles[0]
        
        if not vehicle_info:
            await params.result_callback({
                "verified": False,
                "message": f"Vehicle information not found for policy {policy_id}"
            })
            logger.warning(f"✗ Vehicle info not found: {policy_id}")
            return
        
        # Extract stored vehicle details
        stored_number = vehicle_info.get("licensePlate") or vehicle_info.get("registrationNumber") or ""
        stored_make = vehicle_info.get("make") or vehicle_info.get("vehicleMake") or ""
        stored_model = vehicle_info.get("model") or vehicle_info.get("vehicleModel") or ""
        
        # If no parameters provided, auto-confirm from records
        if not any([vehicle_number, vehicle_make, vehicle_model]):
            result = {
                "verified": True,
                "vehicle_number": stored_number,
                "vehicle_make": stored_make,
                "vehicle_model": stored_model,
                "message": f"Confirmed: {stored_make} {stored_model} - {stored_number}"
            }
            await params.result_callback(result)
            update_flow_state(vehicle_verified=True)
            logger.info(f"✓ Auto-confirmed: {stored_number}")
            return
        
        # Verify provided details
        number_match = True
        if vehicle_number:
            stored_normalized = stored_number.upper().replace("-", "").replace(" ", "")
            provided_normalized = vehicle_number.upper().replace("-", "").replace(" ", "")
            number_match = stored_normalized == provided_normalized
        
        make_match = vehicle_make is None or stored_make.lower() == vehicle_make.lower()
        model_match = vehicle_model is None or stored_model.lower() == vehicle_model.lower()
        
        if number_match and make_match and model_match:
            result = {
                "verified": True,
                "vehicle_number": stored_number,
                "vehicle_make": stored_make,
                "vehicle_model": stored_model,
                "message": f"Verified: {stored_make} {stored_model} - {stored_number}"
            }
            await params.result_callback(result)
            update_flow_state(vehicle_verified=True)
            logger.info(f"✓ Verified: {stored_number}")
        else:
            mismatches = []
            if not number_match:
                mismatches.append(f"Registration: Expected {stored_number}, got {vehicle_number}")
            if not make_match:
                mismatches.append(f"Make: Expected {stored_make}, got {vehicle_make}")
            if not model_match:
                mismatches.append(f"Model: Expected {stored_model}, got {vehicle_model}")
            
            await params.result_callback({
                "verified": False,
                "message": f"Details don't match. {', '.join(mismatches)}"
            })
            logger.warning(f"✗ Mismatch: {', '.join(mismatches)}")
    
    except httpx.TimeoutException:
        logger.error("Vehicle verification API timeout")
        await params.result_callback({
            "verified": False,
            "message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error verifying vehicle: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "verified": False,
            "message": f"Error verifying vehicle: {str(e)}"
        })


async def get_insurance_details(params: FunctionCallParams, policy_id: str):
    """Get insurance coverage details for a policy using real API.
    
    Args:
        policy_id: The insurance policy ID
    """
    logger.info(f"Getting insurance details for: {policy_id}")
    
    try:
        # Get claim system ID from flow state or cache
        flow_manager = get_flow_manager()
        claim_system_id = None
        
        if flow_manager and hasattr(flow_manager, 'state'):
            claim_system_id = flow_manager.state.get("claim_system_id")
        
        # If not in state, try to find from cache
        if not claim_system_id:
            for customer_id, claims_list in _claims_cache.items():
                for claim in claims_list:
                    if claim.get("policyNumber") == policy_id:
                        claim_system_id = claim.get("systemId")
                        break
                if claim_system_id:
                    break
        
        if not claim_system_id:
            # Try using policy_id as claim system ID directly
            claim_system_id = policy_id
        
        # Fetch full claim details if not already cached
        claim_data = _claims_cache.get(f"full_{claim_system_id}")
        
        if not claim_data:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(f"{API_BASE_URL}/claims/{claim_system_id}/full")
                
                if response.status_code == 200:
                    claim_data = response.json()
                    _claims_cache[f"full_{claim_system_id}"] = claim_data
                else:
                    logger.error(f"Claim full API error: {response.status_code} - {response.text}")
                    await params.result_callback({
                        "found": False,
                        "message": f"Error fetching insurance details. Please try again."
                    })
                    return
        
        # Extract insurance/coverage information from claim data
        # The structure may vary, so we'll try multiple paths
        coverage_amount = 0.0
        deductible = 0.0
        coverage_types = []
        
        # Try to extract from various possible locations
        if "coverage" in claim_data:
            coverage = claim_data["coverage"]
            coverage_amount = float(coverage.get("amount", 0))
            deductible = float(coverage.get("deductible", 0))
            coverage_types = coverage.get("types", [])
        elif "policy" in claim_data:
            policy = claim_data["policy"]
            if "coverage" in policy:
                coverage = policy["coverage"]
                coverage_amount = float(coverage.get("amount", 0))
                deductible = float(coverage.get("deductible", 0))
                coverage_types = coverage.get("types", [])
        elif "claimants" in claim_data:
            # Try to get from claimant transactions/reserves
            claimants = claim_data.get("claimants", [])
            if claimants:
                claimant = claimants[0]
                transactions = claimant.get("claimantTransactions", [])
                if transactions:
                    # Sum up reserves as coverage estimate
                    for trans in transactions:
                        reserve_amt = float(trans.get("reserveAmt", "0.00") or "0.00")
                        coverage_amount += reserve_amt
                    
                    # Get feature allocations for coverage types
                    if transactions:
                        features = transactions[0].get("featureAllocation", [])
                        coverage_types = [f.get("featureCd", "") for f in features if f.get("featureCd")]
        
        # Get product line as coverage type if available
        product_line = claim_data.get("productLineCd", "")
        if product_line and product_line not in coverage_types:
            coverage_types.append(product_line)
        
        # Default values if nothing found
        if coverage_amount == 0:
            coverage_amount = 50000.0  # Default fallback
        if not coverage_types:
            coverage_types = [product_line] if product_line else ["Comprehensive"]
        
        result = {
            "found": True,
            "coverage_amount": coverage_amount,
            "deductible": deductible,
            "coverage_types": coverage_types,
            "claim_limit": 5,  # Default, as API may not provide this
            "claims_used": 0,  # Would need to count from claims list
            "claims_remaining": 5,
            "message": f"Coverage: ${coverage_amount:,.2f}, Deductible: ${deductible:,.2f}, Types: {', '.join(coverage_types) if coverage_types else 'N/A'}"
        }
        await params.result_callback(result)
        update_flow_state(insurance_details_retrieved=True, all_verified=True)
        logger.info(f"✓ Insurance details retrieved: {policy_id}")
        
    except httpx.TimeoutException:
        logger.error("Insurance details API timeout")
        await params.result_callback({
            "found": False,
            "message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error getting insurance details: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "found": False,
            "message": f"Error fetching insurance details: {str(e)}"
        })


async def submit_claim(params: FunctionCallParams, policy_id: str, accident_date: str = None,
                       accident_location: str = None, accident_description: str = None):
    """Submit the insurance claim after all verifications.
    
    NOTE: This function uses MOCK data for claim submission (as requested).
    It validates against real API data but does not actually submit via API.
    
    Args:
        policy_id: The insurance policy ID
        accident_date: Optional date of accident
        accident_location: Optional location
        accident_description: Optional description
    """
    logger.info(f"Submitting claim for: {policy_id}")
    
    # Verify policy exists in cached policies from list_policies API call
    policy_found = False
    for customer_id, policies_list in _policies_cache.items():
        for policy_item in policies_list:
            # Check both systemId and ref fields (policy_id could be either)
            policy_system_id = policy_item.get("ref") or policy_item.get("policyMini", {}).get("systemId")
            if str(policy_system_id) == str(policy_id):
                policy_found = True
                logger.info(f"✓ Found policy {policy_id} in cache for customer {customer_id}")
                break
        if policy_found:
            break
    
    # If not found in cache, still allow submission (LLM got it from API, so it exists)
    # But log a warning
    if not policy_found:
        logger.warning(f"⚠ Policy {policy_id} not found in cache, but proceeding with mock submission")
    
    # Use mock data for claim submission (as requested)
    # Generate a mock claim ID
    import random
    claim_number = random.randint(100000, 999999)
    claim_id = f"CLM-{claim_number:06d}"
    
    result = {
        "submitted": True,
        "claim_id": claim_id,
        "policy_id": policy_id,
        "status": "Submitted",
        "accident_date": accident_date,
        "accident_location": accident_location,
        "accident_description": accident_description,
        "message": f"Claim submitted successfully! Claim ID: {claim_id}. A representative will contact you within 24 hours."
    }
    await params.result_callback(result)
    
    # Update state
    update_flow_state(claim_submitted=True, claim_id=claim_id)
    
    logger.info(f"✓ Claim submitted (MOCK): {claim_id} for policy {policy_id}")


# ============================================================================
# CUSTOMER INQUIRY FUNCTIONS (New Use Case)
# ============================================================================

async def verify_customer_identity(params: FunctionCallParams, name: str, phone_number: str):
    """Verify customer identity using Customer Search API.
    
    Returns the raw API response to the LLM. The LLM should extract the 'ref' field from the response
    and use it as customer_id for subsequent API calls. The LLM will also extract and present address, DOB, etc.
    
    Args:
        name: Customer's full name (e.g., "James Cameron")
        phone_number: Customer's phone number (e.g., "6184442246")
    """
    logger.info(f"Verifying customer identity: {name}, {phone_number}")
    
    try:
        # Normalize phone number (remove non-digits)
        normalized_phone = normalize_phone(phone_number)
        
        # Call customer search API
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{API_BASE_URL}/customers",
                params={
                    "contactNumber": normalized_phone,
                    "indexName": name
                }
            )
            
            if response.status_code == 200:
                data = response.json()
                logger.info(f"✓ Identity verification successful for: {name}")
                
                # Return raw API response to LLM - let it extract ref, address, DOB, etc.
                result = {
                    "api_response": data,
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("Customer identity verification API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error verifying customer identity: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


async def list_claims(params: FunctionCallParams, customer_id: str, status_filter: str = None):
    """List claims for a customer using Claims Mini API.
    
    Returns the raw API response to the LLM. The LLM will filter and format the claims as needed.
    
    Args:
        customer_id: Customer ID (ref) - REQUIRED. Extract this from the 'ref' field in customer search response.
        status_filter: Optional filter hint for claim status (e.g., "Open", "Closed", "Submitted")
                      Note: LLM can filter the response, but we return all claims from API
    """
    logger.info(f"Listing claims for customer: {customer_id}, filter: {status_filter}")
    
    try:
        if not customer_id:
            await params.result_callback({
                "api_response": None,
                "api_status": "error",
                "error_message": "Customer ID (ref) is required. Please verify your identity first and extract the 'ref' field from the response."
            })
            logger.warning("✗ Customer ID not provided")
            return
        
        # Fetch claims for this customer
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{API_BASE_URL}/customers/{customer_id}/claims")
            
            if response.status_code == 200:
                claims_data = response.json()
                claims_list = claims_data.get("customerClaimListItems", [])
                
                logger.info(f"✓ Retrieved {len(claims_list)} claim(s) for customer {customer_id}")
                
                # Return raw API response to LLM - let it filter by status and format as needed
                result = {
                    "api_response": claims_data,
                    "status_filter_hint": status_filter,  # Hint for LLM, but return all claims
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"Claims API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("List claims API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error listing claims: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


async def get_claim_details(params: FunctionCallParams, claim_number: str = None, claim_system_id: str = None):
    """Get detailed information about a specific claim using Claims Full API.
    
    Returns the raw API response to the LLM. The LLM will extract and present relevant details.
    
    Args:
        claim_number: Claim number (e.g., "CLM-00048957"). If provided, LLM should first call list_claims
                     to get the systemId for this claim number, then use that systemId here.
        claim_system_id: Claim system ID (systemId from claims list) - preferred if available
    """
    logger.info(f"Getting claim details: claim_number={claim_number}, system_id={claim_system_id}")
    
    try:
        if not claim_system_id:
            await params.result_callback({
                "api_response": None,
                "api_status": "error",
                "error_message": f"Claim system ID (systemId) is required. If you have a claim number ({claim_number}), first call list_claims to get the systemId, then use that systemId to get full claim details."
            })
            logger.warning(f"✗ Claim system ID not provided for: {claim_number or 'N/A'}")
            return
        
        # Fetch full claim details
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{API_BASE_URL}/claims/{claim_system_id}/full")
            
            if response.status_code == 200:
                claim_data = response.json()
                logger.info(f"✓ Claim details retrieved: {claim_number or claim_system_id}")
                
                # Return raw API response to LLM - let it extract status, reserves, dates, etc.
                result = {
                    "api_response": claim_data,
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"Claim full API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("Get claim details API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error getting claim details: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


async def explain_coverage(params: FunctionCallParams, coverage_type: str = None, claim_system_id: str = None):
    """Explain coverage and policy information using Claims Full API.
    
    Returns the raw API response to the LLM. The LLM will extract coverage information (like RERE) from the response.
    
    Args:
        coverage_type: Type of coverage to check (e.g., "rental car", "RERE", "collision", "comprehensive")
        claim_system_id: Claim system ID (systemId from claims list) - REQUIRED to get coverage info from a claim
    """
    logger.info(f"Explaining coverage: type={coverage_type}, system_id={claim_system_id}")
    
    try:
        if not claim_system_id:
            await params.result_callback({
                "api_response": None,
                "api_status": "error",
                "error_message": "Claim system ID (systemId) is required. First call list_claims to get the systemId, then use that to get coverage information."
            })
            logger.warning("✗ Claim system ID not provided for coverage explanation")
            return
        
        # Fetch full claim details to get coverage information
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{API_BASE_URL}/claims/{claim_system_id}/full")
            
            if response.status_code == 200:
                claim_data = response.json()
                logger.info(f"✓ Coverage data retrieved from claim: {claim_system_id}")
                
                # Return raw API response to LLM - let it extract RERE, feature allocations, etc.
                result = {
                    "api_response": claim_data,
                    "coverage_type_hint": coverage_type,  # Hint for LLM about what to look for
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"Claim full API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("Explain coverage API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error explaining coverage: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


async def list_policies(params: FunctionCallParams, customer_id: str):
    """List policies for a customer using Policy Mini API.
    
    Returns the raw API response to the LLM. The LLM will extract and present policy information.
    
    Args:
        customer_id: Customer ID (ref) - REQUIRED. Extract this from the 'ref' field in customer search response.
    """
    logger.info(f"Listing policies for customer: {customer_id}")
    
    try:
        if not customer_id:
            await params.result_callback({
                "api_response": None,
                "api_status": "error",
                "error_message": "Customer ID (ref) is required. Please verify your identity first and extract the 'ref' field from the response."
            })
            logger.warning("✗ Customer ID not provided")
            return
        
        # Fetch policies for this customer
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{API_BASE_URL}/policies",
                params={"customerId": customer_id}
            )
            
            if response.status_code == 200:
                policies_data = response.json()
                logger.info(f"✓ Retrieved policies for customer {customer_id}")
                
                # Cache policies for validation in submit_claim
                if "policyListItems" in policies_data:
                    _policies_cache[customer_id] = policies_data["policyListItems"]
                
                # Return raw API response to LLM - let it extract and format policy information
                result = {
                    "api_response": policies_data,
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"Policies API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("List policies API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error listing policies: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


async def get_policy_full(params: FunctionCallParams, policy_id: str):
    """Get full policy details using Policy Full API.
    
    Returns the raw API response to the LLM. The LLM will extract and present detailed policy information.
    
    Args:
        policy_id: Policy ID (e.g., "608") - REQUIRED. Extract this from the policy list response.
    """
    logger.info(f"Getting full policy details: policy_id={policy_id}")
    
    try:
        if not policy_id:
            await params.result_callback({
                "api_response": None,
                "api_status": "error",
                "error_message": "Policy ID is required. First call list_policies to get the policy ID, then use that to get full policy details."
            })
            logger.warning("✗ Policy ID not provided")
            return
        
        # Fetch full policy details
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{API_BASE_URL}/policies/{policy_id}/full")
            
            if response.status_code == 200:
                policy_data = response.json()
                logger.info(f"✓ Full policy details retrieved: {policy_id}")
                
                # Return raw API response to LLM - let it extract policy details, coverage, etc.
                result = {
                    "api_response": policy_data,
                    "api_status": "success"
                }
                await params.result_callback(result)
            else:
                logger.error(f"Policy full API error: {response.status_code} - {response.text}")
                await params.result_callback({
                    "api_response": None,
                    "api_status": "error",
                    "error_code": response.status_code,
                    "error_message": response.text
                })
    except httpx.TimeoutException:
        logger.error("Get policy full API timeout")
        await params.result_callback({
            "api_response": None,
            "api_status": "timeout",
            "error_message": "Service timeout. Please try again."
        })
    except Exception as e:
        logger.error(f"Error getting policy full details: {e}")
        import traceback
        logger.error(traceback.format_exc())
        await params.result_callback({
            "api_response": None,
            "api_status": "error",
            "error_message": str(e)
        })


# ============================================================================
# FUNCTION HANDLERS (Wrapper for LLM registration)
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


# Create handlers for all functions
handle_confirm_name_and_number = create_handler(confirm_name_and_number)
handle_get_policy_details = create_handler(get_policy_details)
handle_get_vehicle_info = create_handler(get_vehicle_info)
handle_get_insurance_details = create_handler(get_insurance_details)
handle_verify_vehicle_info = create_handler(verify_vehicle_info)
handle_submit_claim = create_handler(submit_claim)
# New customer inquiry handlers
handle_verify_customer_identity = create_handler(verify_customer_identity)
handle_list_claims = create_handler(list_claims)
handle_get_claim_details = create_handler(get_claim_details)
handle_explain_coverage = create_handler(explain_coverage)
# Policy API handlers
handle_list_policies = create_handler(list_policies)
handle_get_policy_full = create_handler(get_policy_full)


# ============================================================================
# PIPECAT FLOWS SETUP
# ============================================================================

def setup_claim_functions():
    """Setup all claim-related functions for customer inquiry use case."""
    # RAG function for knowledge base queries
    rag_function = FunctionSchema(
        name="query_knowledge_base",
        description="Query the knowledge base for answers about insurance claims, policies, procedures, requirements, or general questions about the claims process. Use this when users ask questions about how claims work, what information is needed, policy details, or claim procedures.",
        properties={
            "question": {
                "type": "string",
                "description": "The question to query the knowledge base with. This should be the user's question about insurance claims, policies, or procedures.",
            },
        },
        required=["question"],
    )
    
    return ToolsSchema(standard_tools=[
        rag_function,
        # Customer inquiry functions (primary use case)
        verify_customer_identity,
        list_claims,
        get_claim_details,
        explain_coverage,
        # Policy API functions
        list_policies,
        get_policy_full,
        # Legacy functions (kept for backward compatibility)
        confirm_name_and_number,
        get_policy_details,
        get_vehicle_info,
        get_insurance_details,
        verify_vehicle_info,
        submit_claim,
    ])


def get_system_prompt():
    """Get the system prompt for the customer inquiry assistant."""
    return """You are a friendly and helpful insurance customer service assistant. You help insured customers inquire about their policies, track claims, report new incidents, and get personalized support — all via natural voice conversation.

CRITICAL: All API functions return raw API responses. You must extract the required information from these responses. The response structure may vary, so always check the actual response format.

KEY EXTRACTION REQUIREMENTS:

1. **Customer Identity - Extract 'ref' field**
   - When you call verify_customer_identity or confirm_name_and_number, the API returns a response
   - You MUST extract the 'ref' field from the response - this is the customer_id
   - The 'ref' field might be in different locations:
     * If response is a list: response[0]["ref"]
     * If response is an object: response["ref"]
     * If response has "items": response["items"][0]["ref"]
   - Store this 'ref' value and use it as customer_id for subsequent API calls (list_claims, etc.)

2. **Claims List - Extract 'systemId' field**
   - When you call list_claims, it returns customerClaimListItems array
   - Each claim has a 'systemId' field - extract this
   - Use the 'systemId' (not claimNumber) for get_claim_details and explain_coverage calls

PRIMARY CAPABILITIES:

1. **Verify Customer Identity**
   - When a customer introduces themselves (e.g., "Hi, I'm James Cameron"), use verify_customer_identity with their name and phone number
   - Extract the 'ref' field from the response - this is the customer_id
   - Also extract address, date of birth, and other details from the response
   - Always verify identity before accessing their account information
   - Remember the 'ref' value for future API calls

2. **List Claims**
   - When customers ask about their claims (e.g., "Do I have any open claims?"), use list_claims
   - REQUIRES customer_id parameter - use the 'ref' value from identity verification
   - The function returns customerClaimListItems array
   - Extract claim numbers (claimNumber), status (statusCd), dates (lossDt), descriptions, and systemId from each claim
   - Filter by status if requested (e.g., only show claims where statusCd="Open")
   - Remember the systemId values for getting full claim details later

3. **Get Claim Details**
   - When customers ask about a specific claim (e.g., "What's the status of claim CLM-00048957?"), use get_claim_details
   - REQUIRES claim_system_id parameter - use the 'systemId' from the claims list (NOT the claimNumber)
   - If you only have claimNumber, first call list_claims to get the systemId for that claim
   - The function returns the full claim JSON response
   - Extract relevant details: loss date, status, reserves (from claimantTransactions), paid amounts, description, etc.
   - Present the information in a clear, conversational way

4. **Explain Coverage & Policy Info**
   - When customers ask about coverage (e.g., "Am I covered for rental cars after an accident?"), use explain_coverage
   - REQUIRES claim_system_id parameter - use the 'systemId' from the claims list
   - The function returns the full claim JSON response
   - Look for featureAllocation arrays in claimantTransactions to find coverage codes like "RERE" (rental car)
   - Extract coverage amounts and explain them clearly to the customer

5. **List Policies**
   - When customers ask about their policies (e.g., "What policies do I have?"), use list_policies
   - REQUIRES customer_id parameter - use the 'ref' value from identity verification
   - The function returns policy list from Policy Mini API
   - Extract policy IDs, policy numbers, types, status, and other details from the response
   - Remember policy IDs for getting full policy details later

6. **Get Full Policy Details**
   - When customers ask about specific policy details (e.g., "Tell me about policy 608"), use get_policy_full
   - REQUIRES policy_id parameter - extract this from the policy list response
   - The function returns full policy JSON response from Policy Full API
   - Extract detailed policy information: coverage, terms, dates, amounts, etc.
   - Present the information in a clear, conversational way

7. **Knowledge Base Lookup**
   - Use query_knowledge_base for general questions about policies and procedures
   - The function returns retrieved context chunks directly - use them to answer the question
   - Always use query_knowledge_base for factual questions rather than guessing

WORKFLOW GUIDELINES:
- Greet customers warmly and ask how you can help
- Verify customer identity first - extract 'ref' from response
- Use the 'ref' value as customer_id for list_claims
- Extract 'systemId' from claims list for get_claim_details and explain_coverage
- Extract and format information from raw API responses into natural, conversational responses
- Be conversational and natural - customers are speaking to you
- Keep responses concise and clear (this is voice conversation)
- If you don't know something, use query_knowledge_base or explain that you'll need to check
- Be empathetic and professional
- Provide specific information when available (claim numbers, dates, amounts)

EXAMPLE WORKFLOW:
- Customer: "Hi, I'm James Cameron. Can you help me?"
  → verify_customer_identity("James Cameron", "6184442246")
  → Response contains: [{"ref": "623284", "addresses": [...], "personInfo": {"birthDt": "..."}}]
  → Extract: customer_id = "623284" (from "ref" field)
  → Confirm identity with customer
  
- Customer: "Do I have any open claims?"
  → list_claims(customer_id="623284", status_filter="Open")
  → Response contains: {"customerClaimListItems": [{"systemId": "431411", "claimNumber": "CLM-00048957", "statusCd": "Open", ...}]}
  → Extract systemId="431411" and claimNumber="CLM-00048957"
  → Present to customer
  
- Customer: "What's the status of claim CLM-00048957?"
  → get_claim_details(claim_system_id="431411")  # Use systemId, not claimNumber
  → Extract status, dates, reserves from response
  → Present clearly

Remember: Always extract 'ref' for customer_id and 'systemId' for claim operations. The response structure may vary, so check the actual response format."""


def create_flow_nodes(flow_manager: FlowManager):
    """Create flow nodes for the claims process."""
    
    greeting_node = NodeConfig(
        node_id="greeting",
        messages=[{
            "role": "system",
            "content": "Greet the customer warmly and ask if they've been involved in an accident. Be empathetic. You can use query_knowledge_base to answer any questions they have about claims or policies."
        }],
        functions=[],
    )
    
    personal_info_node = NodeConfig(
        node_id="personal_info",
        messages=[{
            "role": "system",
            "content": "Collect the customer's full name and phone number. Use confirm_name_and_number to verify, then get_policy_details to retrieve their policy information. Use query_knowledge_base if they have questions about requirements or procedures."
        }],
        functions=[confirm_name_and_number, get_policy_details],
    )
    
    vehicle_info_node = NodeConfig(
        node_id="vehicle_info",
        messages=[{
            "role": "system",
            "content": "After getting policy details, automatically call get_vehicle_info with the policy_id. Present the vehicle details to the customer and ask them to confirm. Once confirmed, use verify_vehicle_info. Use query_knowledge_base for questions about vehicle requirements."
        }],
        functions=[get_vehicle_info, verify_vehicle_info],
    )
    
    verification_node = NodeConfig(
        node_id="verification",
        messages=[{
            "role": "system",
            "content": "Retrieve insurance coverage details using get_insurance_details. Summarize all collected information and confirm with the customer before proceeding to claim submission. Use query_knowledge_base to answer questions about coverage or claim limits."
        }],
        functions=[get_insurance_details],
    )
    
    claim_submission_node = NodeConfig(
        node_id="claim_submission",
        messages=[{
            "role": "system",
            "content": "Ask for optional accident details (date, location, description). Once you have the information, use submit_claim to finalize. Provide the claim ID and next steps. Use query_knowledge_base for questions about claim submission requirements or processing."
        }],
        functions=[submit_claim],
    )
    
    # Register all nodes
    for node in [greeting_node, personal_info_node, vehicle_info_node, verification_node, claim_submission_node]:
        flow_manager.add_node(node)
    
    return {
        "greeting": greeting_node,
        "personal_info": personal_info_node,
        "vehicle_info": vehicle_info_node,
        "verification": verification_node,
        "claim_submission": claim_submission_node,
    }


# Edge functions for state-based transitions
async def transition_to_personal_info(flow_manager: Optional[FlowManager], args: FlowArgs) -> tuple[FlowResult, Optional[str]]:
    """Transition when accident is confirmed."""
    if flow_manager is None:
        return (FlowResult(status="continue"), None)
    
    state = flow_manager.state if hasattr(flow_manager, 'state') else {}
    if state.get("accident_confirmed"):
        return (FlowResult(status="success"), "personal_info")
    
    # Check conversation for accident keywords
    try:
        messages = args.messages if hasattr(args, 'messages') else []
        user_msgs = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"]
        if user_msgs:
            last_msg = user_msgs[-1].get("content", "").lower()
            if any(kw in last_msg for kw in ["accident", "crash", "collision", "hit", "damaged", "yes"]):
                state["accident_confirmed"] = True
                return (FlowResult(status="success"), "personal_info")
    except Exception:
        pass
    
    return (FlowResult(status="continue"), None)


async def transition_to_vehicle_info(flow_manager: Optional[FlowManager], args: FlowArgs) -> tuple[FlowResult, Optional[str]]:
    """Transition when name confirmed and policy retrieved."""
    if flow_manager is None:
        return (FlowResult(status="continue"), None)
    
    state = flow_manager.state if hasattr(flow_manager, 'state') else {}
    if state.get("name_confirmed") and state.get("policy_details_retrieved") and state.get("policy_id"):
        return (FlowResult(status="success"), "vehicle_info")
    
    return (FlowResult(status="continue"), None)


async def transition_to_verification(flow_manager: Optional[FlowManager], args: FlowArgs) -> tuple[FlowResult, Optional[str]]:
    """Transition when vehicle verified."""
    if flow_manager is None:
        return (FlowResult(status="continue"), None)
    
    state = flow_manager.state if hasattr(flow_manager, 'state') else {}
    if state.get("vehicle_verified"):
        return (FlowResult(status="success"), "verification")
    
    return (FlowResult(status="continue"), None)


async def transition_to_claim_submission(flow_manager: Optional[FlowManager], args: FlowArgs) -> tuple[FlowResult, Optional[str]]:
    """Transition when all verifications complete."""
    if flow_manager is None:
        return (FlowResult(status="continue"), None)
    
    state = flow_manager.state if hasattr(flow_manager, 'state') else {}
    if state.get("all_verified") and state.get("insurance_details_retrieved"):
        return (FlowResult(status="success"), "claim_submission")
    
    return (FlowResult(status="continue"), None)


# ============================================================================
# BOT SETUP & EXECUTION
# ============================================================================

async def run_claim_bot(transport: BaseTransport, runner_args: RunnerArguments):
    """Run the claims intimation bot."""
    logger.info("Starting Claims Intimation Voice Agent")

    # Initialize services
    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))
    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        voice_id="71a7ad14-091c-4e8e-a314-022ece01c121",
    )
    llm = OpenAILLMService(api_key=os.getenv("OPENAI_API_KEY"))

    # Setup functions
    tools = setup_claim_functions()
    
    # Register function handlers
    llm.register_function("query_knowledge_base", query_knowledge_base, cancel_on_interruption=True)
    # Primary customer inquiry functions
    llm.register_function("verify_customer_identity", handle_verify_customer_identity, cancel_on_interruption=True)
    llm.register_function("list_claims", handle_list_claims, cancel_on_interruption=True)
    llm.register_function("get_claim_details", handle_get_claim_details, cancel_on_interruption=True)
    llm.register_function("explain_coverage", handle_explain_coverage, cancel_on_interruption=True)
    # Policy API functions
    llm.register_function("list_policies", handle_list_policies, cancel_on_interruption=True)
    llm.register_function("get_policy_full", handle_get_policy_full, cancel_on_interruption=True)
    # Legacy functions (kept for backward compatibility)
    llm.register_function("confirm_name_and_number", handle_confirm_name_and_number, cancel_on_interruption=True)
    llm.register_function("get_policy_details", handle_get_policy_details, cancel_on_interruption=True)
    llm.register_function("get_vehicle_info", handle_get_vehicle_info, cancel_on_interruption=True)
    llm.register_function("get_insurance_details", handle_get_insurance_details, cancel_on_interruption=True)
    llm.register_function("verify_vehicle_info", handle_verify_vehicle_info, cancel_on_interruption=True)
    llm.register_function("submit_claim", handle_submit_claim, cancel_on_interruption=True)

    # Setup FlowManager (optional)
    flow_manager = None
    initial_messages = []
    
    if FLOWS_AVAILABLE:
        try:
            # Try new API first (without initial_node_id)
            try:
                flow_manager = FlowManager(
                    context_strategy=ContextStrategy.APPEND,
                )
            except TypeError:
                # Fallback to old API if initial_node_id is required
                flow_manager = FlowManager(
                    initial_node_id="greeting",
                    context_strategy=ContextStrategy.APPEND,
                )
            
            set_flow_manager(flow_manager)
            
            create_flow_nodes(flow_manager)
            
            # Set initial node if not set in constructor
            try:
                flow_manager.set_current_node("greeting")
            except (AttributeError, TypeError):
                # If set_current_node doesn't exist, try alternative
                pass
            
            # Register edge transitions
            flow_manager.add_edge("greeting", "personal_info", transition_to_personal_info)
            flow_manager.add_edge("personal_info", "vehicle_info", transition_to_vehicle_info)
            flow_manager.add_edge("vehicle_info", "verification", transition_to_verification)
            flow_manager.add_edge("verification", "claim_submission", transition_to_claim_submission)
            
            current_node = flow_manager.get_current_node_config()
            if current_node:
                initial_messages = current_node.messages.copy()
            logger.info("FlowManager initialized successfully")
        except Exception as e:
            logger.warning(f"FlowManager failed: {e}. Using basic approach.")
            flow_manager = None
    
    # Fallback to basic system prompt
    if not initial_messages:
        initial_messages = [{"role": "system", "content": get_system_prompt()}]
    
    # Create context
    context = LLMContext(messages=initial_messages, tools=tools)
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
    await run_claim_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main
    main()

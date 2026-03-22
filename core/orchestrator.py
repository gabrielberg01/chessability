from .engine_module import EngineModule
from .concept_detector import ConceptDetector
from .explanation_module import ExplanationModule

class Orchestrator:
    def __init__(self, stockfish_path: str, use_mock_explainer: bool = False, explainer_model: str = "llama-3.3-70b-versatile", explainer_provider: str = "groq"):
        self.engine = EngineModule(stockfish_path)
        self.concepts = ConceptDetector()
        self.explainer = ExplanationModule(use_mock=use_mock_explainer, model=explainer_model, provider=explainer_provider)

    def process_move(self, fen: str, user_move: str, is_ai_move: bool = False) -> dict:
        """
        FIXED: Removed invalid quit() call, added better error context.
        """
        # 1. Engine analysis
        move_data = self.engine.analyze(fen, user_move)
        
        # 2. Concept detection
        concepts = self.concepts.detect(fen)
        
        # 3. Generate explanation
        explanation = self.explainer.generate(fen, move_data, concepts, is_ai_move=is_ai_move)
        
        return {
            "quality": move_data.get('quality', 'Unknown'),
            "eval_diff": move_data.get('eval_diff', 0),
            "best_move": move_data.get('best_move', '?'),
            "concept_tags": concepts,
            "explanation": explanation,
            # Extra debug info
            "baseline_score": move_data.get('baseline_score', 0),
            "user_score": move_data.get('engine_score', 0)
        }
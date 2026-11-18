"""Local application: current workflows plus read-only historical records."""
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from runtime_paths import SOURCE, prepare_runtime
from app_ui import APP_VERSION, render_page
from legacy_archive import install_archive_routes
from project_api import install_project_routes
from document_api import install_document_routes
from knowledge_api import install_knowledge_routes
from rule_api import install_rule_routes
from cad_api import install_cad_routes
from cad_semantic_api import install_semantic_routes
from workflow_api import install_workflow_routes

prepare_runtime()
app = FastAPI(title='道路线形核对', docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1','localhost','testserver'])

@app.get('/')
def index():return RedirectResponse('/guide',status_code=307)

@app.get('/start')
def start_page():return render_page('start.html')

@app.get('/guide')
def guide():return render_page('guide.html')

@app.get('/api/health')
def health():
    return {'status':'ok','stage':'CAD_ATTRIBUTE_INSPECTION','version':APP_VERSION,
        'capabilities':['VERSIONED_PROJECT_DATA','DWG_DXF_IMPORT','CAD_ROUTE_SELECTION',
            'PROFILE_AND_SECTION_ATTRIBUTES','SOURCE_BOUND_RULE_CHECKS','PDF_PAGE_EVIDENCE',
            'LOCAL_RETRIEVAL','RETRIEVAL_STRATEGY_EVALUATION','REPORT_BOUND_AI','REPORT_EXPORT',
            'BATCH_DELETE_UNDO','READ_ONLY_LEGACY_ARCHIVE','MODULAR_DETAIL_CHECKS'],
        'formal_check_implemented':True,'conditional_comparison_implemented':True,
        'whole_drawing_certification':False,'external_model_required':False,
        'ai':{'optional':True,'automatic_calls':False,'scope':'CURRENT_REPORT'},
        'legacy_workflows':'READ_ONLY_ARCHIVE'}

# Compatibility paths must precede /static and parameterized modern endpoints.
install_archive_routes(app)
install_project_routes(app)
install_document_routes(app)
install_knowledge_routes(app)
install_rule_routes(app)
install_cad_routes(app)
install_semantic_routes(app)
install_workflow_routes(app)
app.mount('/static',StaticFiles(directory=SOURCE/'static'),name='static')

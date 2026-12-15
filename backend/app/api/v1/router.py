from fastapi import APIRouter

from app.api.v1.endpoints.activity import router as activity_router
from app.api.v1.endpoints.agent import router as agent_router
from app.api.v1.endpoints.agent_sessions import router as agent_sessions_router
from app.api.v1.endpoints.agri_bipv_desalination import (
    router as agri_bipv_desalination_router,
)
from app.api.v1.endpoints.alerts import router as alerts_router
from app.api.v1.endpoints.algorithm_comparison import (
    router as algorithm_comparison_router,
)
from app.api.v1.endpoints.algorithm_ranking import router as algorithm_ranking_router
from app.api.v1.endpoints.ancillary_markets import router as ancillary_markets_router
from app.api.v1.endpoints.asset_diagnostics import router as asset_diagnostics_router
from app.api.v1.endpoints.assets import router as assets_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.baseline_delta import router as baseline_delta_router
from app.api.v1.endpoints.benchmark_report import router as benchmark_report_router
from app.api.v1.endpoints.building_profiles import router as building_profiles_router
from app.api.v1.endpoints.buildings import router as buildings_router
from app.api.v1.endpoints.champion_challenger import (
    router as champion_challenger_router,
)
from app.api.v1.endpoints.ci_flexibility import router as ci_flexibility_router
from app.api.v1.endpoints.clean_energy_compliance import (
    router as clean_energy_compliance_router,
)
from app.api.v1.endpoints.community_markets import router as community_markets_router
from app.api.v1.endpoints.comparisons import router as comparisons_router
from app.api.v1.endpoints.compliance import router as compliance_router
from app.api.v1.endpoints.confidence_intervals import (
    router as confidence_intervals_router,
)
from app.api.v1.endpoints.config import router as config_router
from app.api.v1.endpoints.conformal_calibration import (
    router as conformal_calibration_router,
)
from app.api.v1.endpoints.csv_upload import router as csv_upload_router
from app.api.v1.endpoints.datasets import router as datasets_router
from app.api.v1.endpoints.dispatch_studies import router as dispatch_studies_router
from app.api.v1.endpoints.district_planning import router as district_planning_router
from app.api.v1.endpoints.dro_dispatch import router as dro_dispatch_router
from app.api.v1.endpoints.dso_deferral import router as dso_deferral_router
from app.api.v1.endpoints.engines import router as engines_router
from app.api.v1.endpoints.environments import router as environments_router
from app.api.v1.endpoints.ev_depot import router as ev_depot_router
from app.api.v1.endpoints.experiment_explanations import (
    router as experiment_explanations_router,
)
from app.api.v1.endpoints.experiments import router as experiments_router
from app.api.v1.endpoints.explanations import router as explanations_router
from app.api.v1.endpoints.flexibility import router as flexibility_router
from app.api.v1.endpoints.forecast_tasks import router as forecast_tasks_router
from app.api.v1.endpoints.forecast_verification import (
    router as forecast_verification_router,
)
from app.api.v1.endpoints.grid_code_vvo import router as grid_code_vvo_router
from app.api.v1.endpoints.grid_congestion import router as grid_congestion_router
from app.api.v1.endpoints.heavy_industry_offshore import (
    router as heavy_industry_offshore_router,
)
from app.api.v1.endpoints.import_export import router as import_export_router
from app.api.v1.endpoints.industrial_municipal import (
    router as industrial_municipal_router,
)
from app.api.v1.endpoints.integrations import router as integrations_router
from app.api.v1.endpoints.jobs import router as jobs_router
from app.api.v1.endpoints.lecs import router as lecs_router
from app.api.v1.endpoints.library import router as library_router
from app.api.v1.endpoints.market_compliance import router as market_compliance_router
from app.api.v1.endpoints.market_prices import router as market_prices_router
from app.api.v1.endpoints.models import router as models_router
from app.api.v1.endpoints.multi_energy import router as multi_energy_router
from app.api.v1.endpoints.network_flex import router as network_flex_router
from app.api.v1.endpoints.ngsi_ld import router as ngsi_ld_router
from app.api.v1.endpoints.notifications import router as notifications_router
from app.api.v1.endpoints.p2x_hydrogen import router as p2x_hydrogen_router
from app.api.v1.endpoints.pareto import router as pareto_router
from app.api.v1.endpoints.portfolio_reports import (
    router as portfolio_reports_router,
)
from app.api.v1.endpoints.regulation import router as regulation_router
from app.api.v1.endpoints.renewable_thermal_hubs import (
    router as renewable_thermal_hubs_router,
)
from app.api.v1.endpoints.research_analytics import (
    router as research_analytics_router,
)
from app.api.v1.endpoints.rule_extraction import router as rule_extraction_router
from app.api.v1.endpoints.scenarios import router as scenarios_router
from app.api.v1.endpoints.schedules import router as schedules_router
from app.api.v1.endpoints.simulations import router as simulations_router
from app.api.v1.endpoints.sizing import router as sizing_router
from app.api.v1.endpoints.stochastic_stability import (
    router as stochastic_stability_router,
)
from app.api.v1.endpoints.strategies import router as strategies_router
from app.api.v1.endpoints.study_pipelines import router as study_pipelines_router
from app.api.v1.endpoints.system_adequacy import router as system_adequacy_router
from app.api.v1.endpoints.tariffs import router as tariffs_router
from app.api.v1.endpoints.tasks import router as tasks_router
from app.api.v1.endpoints.thermal_systems import router as thermal_systems_router
from app.api.v1.endpoints.transport_hubs import router as transport_hubs_router
from app.api.v1.endpoints.workspaces import router as workspaces_router

api_router = APIRouter()
api_router.include_router(agent_router)
api_router.include_router(agent_sessions_router)
api_router.include_router(experiment_explanations_router)
api_router.include_router(auth_router)
api_router.include_router(config_router)
api_router.include_router(environments_router)
api_router.include_router(buildings_router)
api_router.include_router(building_profiles_router)
api_router.include_router(lecs_router)
api_router.include_router(assets_router)
api_router.include_router(sizing_router)
api_router.include_router(comparisons_router)
api_router.include_router(algorithm_comparison_router)
api_router.include_router(scenarios_router)
api_router.include_router(strategies_router)
api_router.include_router(simulations_router)
api_router.include_router(explanations_router)
api_router.include_router(confidence_intervals_router)
api_router.include_router(conformal_calibration_router)
api_router.include_router(pareto_router)
api_router.include_router(portfolio_reports_router)
api_router.include_router(algorithm_ranking_router)
api_router.include_router(baseline_delta_router)
api_router.include_router(benchmark_report_router)
api_router.include_router(jobs_router)
api_router.include_router(tasks_router)
api_router.include_router(import_export_router)
api_router.include_router(csv_upload_router)
api_router.include_router(workspaces_router)
api_router.include_router(library_router)
api_router.include_router(engines_router)
api_router.include_router(experiments_router)
api_router.include_router(compliance_router)
api_router.include_router(rule_extraction_router)
api_router.include_router(datasets_router)
api_router.include_router(models_router)
api_router.include_router(schedules_router)
api_router.include_router(notifications_router)
api_router.include_router(alerts_router)
api_router.include_router(forecast_tasks_router)
api_router.include_router(flexibility_router)
api_router.include_router(champion_challenger_router)
api_router.include_router(forecast_verification_router)
api_router.include_router(activity_router)
api_router.include_router(dro_dispatch_router)
api_router.include_router(regulation_router)
api_router.include_router(market_prices_router)
api_router.include_router(ngsi_ld_router)
api_router.include_router(tariffs_router)
api_router.include_router(integrations_router)
api_router.include_router(research_analytics_router)
api_router.include_router(district_planning_router)
api_router.include_router(dispatch_studies_router)
api_router.include_router(multi_energy_router)
api_router.include_router(ev_depot_router)
api_router.include_router(grid_congestion_router)
api_router.include_router(network_flex_router)
api_router.include_router(study_pipelines_router)
api_router.include_router(ancillary_markets_router)
api_router.include_router(market_compliance_router)
api_router.include_router(asset_diagnostics_router)
api_router.include_router(clean_energy_compliance_router)
api_router.include_router(p2x_hydrogen_router)
api_router.include_router(thermal_systems_router)
api_router.include_router(grid_code_vvo_router)
api_router.include_router(community_markets_router)
api_router.include_router(dso_deferral_router)
api_router.include_router(system_adequacy_router)
api_router.include_router(stochastic_stability_router)
api_router.include_router(ci_flexibility_router)
api_router.include_router(industrial_municipal_router)
api_router.include_router(renewable_thermal_hubs_router)
api_router.include_router(transport_hubs_router)
api_router.include_router(heavy_industry_offshore_router)
api_router.include_router(agri_bipv_desalination_router)

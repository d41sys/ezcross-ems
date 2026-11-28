#!/bin/sh
# Validates the SysML v2 architecture model with the OMG pilot implementation and redraws the diagrams.
# Needs Java 21+ and gh. First run downloads the pilot kernel (126 MB) into ~/.cache/sysml-v2.
# Exit code: 0 = no errors, 1 = model errors, 2 = tool failure, 3 = a diagram failed to render.
set -eu

VERSION=0.63.1
RELEASE=2026-09.1
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CACHE=${SYSML_CACHE:-$HOME/.cache/sysml-v2}
MODEL=docs/architecture/model/ezcross-platform.sysml
OUT=docs/architecture/diagrams
S=EzcrossPlatform::Structure

# Homebrew keeps openjdk@21 off PATH, so look there before falling back to `java`.
if [ -z "${JAVA:-}" ]; then
  JAVA=java
  [ -x /opt/homebrew/opt/openjdk@21/bin/java ] && JAVA=/opt/homebrew/opt/openjdk@21/bin/java
fi
if ! "$JAVA" -version 2>&1 | grep -qE 'version "(2[1-9]|[3-9][0-9])'; then
  echo "sysml-check: Java 21 or newer is required; set JAVA=/path/to/java" >&2
  exit 2
fi

if [ ! -f "$CACHE/sysml/jupyter-sysml-kernel-$VERSION-all.jar" ]; then
  mkdir -p "$CACHE"
  gh release download "$RELEASE" -R Systems-Modeling/SysML-v2-Pilot-Implementation \
    -p "jupyter-sysml-kernel-$VERSION.zip" -D "$CACHE" --clobber
  unzip -q -o "$CACHE/jupyter-sysml-kernel-$VERSION.zip" -d "$CACHE"
  rm "$CACHE/jupyter-sysml-kernel-$VERSION.zip"
fi

cd "$ROOT"
mkdir -p "$OUT"
# Each diagram: <file> <view> <styles> <elements>
# COMPTREE lists ports inside their block. As separate boxes they made the diagrams up to 4,462 px wide.
status=0
"$JAVA" -cp "$CACHE/sysml/jupyter-sysml-kernel-$VERSION-all.jar" scripts/SysmlCheck.java "$CACHE/sysml/sysml.library" "$MODEL" \
  "$OUT/bdd-context.svg" Tree TB,COMPTREE \
    "$S::EmsPlatformContext,$S::Client,$S::DesktopApp,$S::WebBrowser,$S::LlmProvider,$S::IoePlatform" \
  "$OUT/bdd-deployments.svg" Tree TB,COMPTREE \
    "$S::Deployment,$S::LocalDeployment,$S::ServerDeployment,$S::LocalSupervisor,$S::SignInGateway" \
  "$OUT/bdd-services.svg" Tree TB,COMPTREE \
    "$S::PlatformServices,$S::AccessControl,$S::ApplicationApi,$S::AiAgent,$S::ApprovalPolicy,$S::Scheduler,$S::JobRunner" \
  "$OUT/bdd-workbench.svg" Tree TB,COMPTREE \
    "$S::WorkbenchUI,$S::PlanningCanvas,$S::AssetInspector,$S::RunsPanel,$S::DatasetsPanel,$S::AgentPanel,$S::SiteModelRules" \
  "$OUT/bdd-providers-and-stores.svg" Tree TB,COMPTREE \
    "$S::AlgorithmProvider,$S::LocalEngine,$S::SimulationEngine,$S::OptimisationEngine,$S::ForecastingEngine,$S::ExplanationEngine,$S::PartnerAlgorithmProvider,$S::Stores,$S::Database,$S::DatasetFileStore,$S::ExperimentRecordStore" \
  > "$CACHE/last.log" 2>&1 || status=$?
grep -vE '^log4j|^Reading ' "$CACHE/last.log" || true
exit "$status"

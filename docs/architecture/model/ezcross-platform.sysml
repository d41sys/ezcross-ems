/**
 * ezcross-ems platform: structural model (block definitions).
 *
 * Status: structure agreed by the owner on 2026-11-18 (ADR 0014).
 * Technology-free on purpose: each part definition is a responsibility,
 * not a product. Requirements D1 and D2 were decided on 2026-11-12.
 * Requirements P1 to P5 are still proposals.
 */
package EzcrossPlatform {

    package Items {
        doc /* Things that flow between parts or are stored. */

        item def Asset;
        item def AssetConnection;
        item def ValidationIssue;
        item def ViewLayout {
            doc /* Position and style of assets in one view. Never part of the site model. */
        }
        item def SiteModel {
            doc /* The single description of an environment. */
            item assets : Asset[0..*];
            item connections : AssetConnection[0..*];
        }
        item def Dataset;
        item def RunRequest;
        item def RunResult;
        item def Explanation;
        item def ProgressEvent;
        item def AgentMessage;
        item def ApprovalRequest;
        item def ToolCall;
        item def Credential;
    }

    package Interfaces {
        private import Items::*;

        port def ApiPort {
            doc /* The only way to read or change platform data. */
            in item credential : Credential;
            in item runRequest : RunRequest;
            in item siteModel : SiteModel;
            in item dataset : Dataset;
            out item runResult : RunResult;
            out item progress : ProgressEvent;
        }
        port def AgentStreamPort {
            doc /* Two-way typed stream between the workbench and the agent. */
            in item userMessage : AgentMessage;
            out item agentMessage : AgentMessage;
            out item approvalRequest : ApprovalRequest;
        }
        port def ToolPort {
            doc /* Tools the application offers to the agent. */
            in item call : ToolCall;
            out item result : RunResult;
        }
        port def JobPort {
            in item request : RunRequest;
            out item progress : ProgressEvent;
            out item result : RunResult;
        }
        port def AlgorithmPort {
            doc /* One contract for every algorithm provider, local or partner. */
            in item request : RunRequest;
            in item dataset : Dataset;
            out item result : RunResult;
            out item explanation : Explanation;
        }
        port def ValidationPort {
            in item siteModel : SiteModel;
            out item issues : ValidationIssue[0..*];
        }
        port def StorePort;
        port def LlmPort;
        port def SupervisionPort;
    }

    package Structure {
        private import Items::*;
        private import Interfaces::*;

        // ---- Clients -------------------------------------------------

        abstract part def Client {
            part ui : WorkbenchUI;
        }
        part def DesktopApp :> Client {
            port supervision : ~SupervisionPort;
        }
        part def WebBrowser :> Client;

        part def WorkbenchUI {
            doc /* One interface for desktop and browser, built from panels. */
            part planningCanvas : PlanningCanvas;
            part assetInspector : AssetInspector;
            part runsPanel : RunsPanel;
            part datasetsPanel : DatasetsPanel;
            part agentPanel : AgentPanel;
            ref part rules : SiteModelRules;
            port api : ~ApiPort;
            port agentStream : ~AgentStreamPort;
        }
        part def PlanningCanvas {
            doc /* Schematic, map and 3D views of one site model. */
            item layouts : ViewLayout[0..*];
        }
        part def AssetInspector;
        part def RunsPanel;
        part def DatasetsPanel;
        part def AgentPanel;

        // ---- Shared rules --------------------------------------------

        part def SiteModelRules {
            doc /* Validation rules, written once. Used by the workbench,
                   the application API and the algorithm providers. */
            port validation : ValidationPort;
        }

        // ---- Platform services ---------------------------------------

        part def PlatformServices {
            doc /* One copy per researcher's computer or per lab server. */
            part accessControl : AccessControl;
            part api : ApplicationApi;
            part agent : AiAgent;
            part scheduler : Scheduler;
            part jobRunner : JobRunner;
            part providers : AlgorithmProvider[1..*];
            part stores : Stores;
            part rules : SiteModelRules;

            connect agent.tools to api.tools;
            connect api.jobs to jobRunner.jobs;
            connect scheduler.jobs to jobRunner.scheduled;
            connect jobRunner.algorithms to providers.algorithm;
            connect api.store to stores.access;
            connect api.validation to rules.validation;
        }
        part def AccessControl {
            doc /* Sign-in, and who may see which workspace. */
        }
        part def ApplicationApi {
            doc /* Workspaces, environments, datasets, runs, results. */
            port clients : ApiPort;
            port tools : ToolPort;
            port jobs : ~JobPort;
            port store : ~StorePort;
            port validation : ~ValidationPort;
        }
        part def AiAgent {
            doc /* Reasoning loop. Acts only through tools, and asks for
                   approval before any change. */
            part approvalPolicy : ApprovalPolicy;
            port stream : AgentStreamPort;
            port tools : ~ToolPort;
            port llm : ~LlmPort;
        }
        part def ApprovalPolicy;
        part def Scheduler {
            doc /* Timed and repeating runs. */
            port jobs : ~JobPort;
        }
        part def JobRunner {
            doc /* Queue, progress and cancel for long calculations. */
            port jobs : JobPort;
            port scheduled : JobPort;
            port algorithms : ~AlgorithmPort;
        }

        // ---- Algorithm providers --------------------------------------

        abstract part def AlgorithmProvider {
            port algorithm : AlgorithmPort;
        }
        abstract part def LocalEngine :> AlgorithmProvider;
        part def SimulationEngine :> LocalEngine;
        part def OptimisationEngine :> LocalEngine;
        part def ForecastingEngine :> LocalEngine;
        part def ExplanationEngine :> LocalEngine;
        part def PartnerAlgorithmProvider :> AlgorithmProvider {
            doc /* Algorithms that run on the IoE platform. */
        }

        // ---- Stores ---------------------------------------------------

        part def Stores {
            part database : Database;
            part datasetFiles : DatasetFileStore;
            part experimentRecords : ExperimentRecordStore;
            port access : StorePort;
        }
        part def Database;
        part def DatasetFileStore;
        part def ExperimentRecordStore;

        // ---- Deployment -----------------------------------------------

        abstract part def Deployment {
            part services : PlatformServices;
        }
        part def LocalDeployment :> Deployment {
            doc /* On a researcher's computer. */
            part supervisor : LocalSupervisor;
        }
        part def ServerDeployment :> Deployment {
            doc /* On a lab server shared by several researchers. */
            part gateway : SignInGateway;
        }
        part def LocalSupervisor {
            doc /* Starts, stops and updates the services. Desktop only. */
            port supervision : SupervisionPort;
        }
        part def SignInGateway;

        // ---- External systems -----------------------------------------

        part def LlmProvider {
            port llm : LlmPort;
        }
        part def IoePlatform;

        // ---- Context ----------------------------------------------------

        part def EmsPlatformContext {
            doc /* The whole system with the systems around it. */
            part desktopApps : DesktopApp[0..*];
            part browsers : WebBrowser[0..*];
            part localDeployments : LocalDeployment[0..*];
            part serverDeployments : ServerDeployment[0..*];
            part llmProviders : LlmProvider[1..*];
            part ioePlatform : IoePlatform[0..1];
        }
    }

    package Requirements {
        private import Structure::*;

        requirement def <D1> RunsLocallyAndOnServer {
            doc /* Decided by the owner on 2026-11-12: the platform runs both on
                   a researcher's computer and on a lab server. */
            subject context : EmsPlatformContext;
        }
        requirement def <D2> LocalAndServerDataSeparate {
            doc /* Decided by the owner on 2026-11-12: data on a researcher's
                   computer and data on the lab server are kept separate; the
                   app connects to one or the other, nothing is synchronised. */
            subject deployment : Deployment;
        }

        // Capabilities the owner asked for.
        requirement def <C1> EnvironmentPlanning {
            doc /* A researcher can plan an environment on a 2D or 3D canvas. */
            subject ui : WorkbenchUI;
        }
        requirement def <C2> AssetConfiguration {
            doc /* A researcher can configure every energy asset of an environment. */
            subject ui : WorkbenchUI;
        }
        requirement def <C3> AgentAssistance {
            doc /* An AI agent can carry out platform tasks for a researcher. */
            subject agent : AiAgent;
        }
        requirement def <C4> ExplainableResults {
            doc /* Results of AI-based algorithms come with an explanation. */
            subject provider : AlgorithmProvider;
        }
        requirement def <C5> DatasetManagement {
            doc /* A researcher can add, version, inspect and remove datasets. */
            subject stores : Stores;
        }
        requirement def <C6> PartnerAlgorithms {
            doc /* The platform can run algorithms offered by the IoE platform. */
            subject provider : PartnerAlgorithmProvider;
        }

        // Proposed design rules. Not agreed.
        requirement def <P1> OneUserInterface {
            doc /* Proposed: desktop and browser show the same workbench. */
            subject client : Client;
        }
        requirement def <P2> SingleSiteModel {
            doc /* Proposed: validation rules exist once and are used by the
                   workbench, the application API and the algorithm providers. */
            subject rules : SiteModelRules;
        }
        requirement def <P3> ApiIsTheOnlyDoor {
            doc /* Proposed: users and the agent read and change data only
                   through the application API. */
            subject api : ApplicationApi;
        }
        requirement def <P4> AgentAsksApproval {
            doc /* Proposed: the agent asks for approval before any change. */
            subject agent : AiAgent;
        }
        requirement def <P5> LongCalculationsAreJobs {
            doc /* Proposed: a long calculation is always a job with progress
                   and cancel. */
            subject runner : JobRunner;
        }
    }
}

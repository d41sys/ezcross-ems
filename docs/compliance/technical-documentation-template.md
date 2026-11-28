# EU AI Act Technical Documentation Template

**Document Version**: 1.0  
**Last Updated**: 2026-07-22  
**AI System**: DigiRES Advanced Optimization Platform  
**Risk Classification**: High-Risk AI System (Annex III, Category 2)  
**Regulation**: EU Regulation 2024/1689 (EU AI Act)  

---

## 1. General Information

### 1.1 AI System Identification
- **System Name**: DigiRES Advanced Optimization Platform
- **Version**: [To be filled per release]
- **Provider**: [Organization name]
- **Provider Contact**: [Email/address]
- **Date of Development**: [Start date] - [Current date]

### 1.2 Intended Purpose
The DigiRES platform is a high-risk AI system designed to optimize energy consumption, storage dispatch, and peer-to-peer trading in multi-energy districts. The system uses deep reinforcement learning (SAC, PPO, QMIX) and hybrid optimization algorithms to make automated decisions affecting:

- Energy cost optimization (financial impact)
- Battery storage dispatch schedules (infrastructure management)
- Peer-to-peer energy trading (market participation)
- HVAC control recommendations (comfort and safety)

**Compliance Note**: As an AI system that makes decisions with potential economic and infrastructure impact, DigiRES is classified as **high-risk** under EU AI Act Annex III, Category 2 (Management and operation of critical infrastructure).

---

## 2. System Architecture (Article 11, Para 1)

### 2.1 Overall System Design

```
┌─────────────────────────────────────────────────────────────┐
│ USER INTERFACE LAYER                                        │
│ - Algorithm selection with smart recommendations            │
│ - Manual override controls (EU AI Act compliance)           │
│ - Explainability dashboard (SHAP, counterfactuals)          │
└─────────────────────────────────────────────────────────────┘
                             ↕
┌─────────────────────────────────────────────────────────────┐
│ EXPLAINABILITY LAYER (XAI)                                  │
│ - SHAP feature importance (TreeExplainer, DeepExplainer)    │
│ - Counterfactual "what-if" generator                        │
│ - Natural language explanation templates                    │
│ - Rule extraction from trained policies                     │
└─────────────────────────────────────────────────────────────┘
                             ↕
┌─────────────────────────────────────────────────────────────┐
│ DECISION ENGINE (AI Algorithms)                             │
│ - SAC (Soft Actor-Critic): Single-building optimization     │
│ - PPO (Proximal Policy Optimization): Discrete controls     │
│ - QMIX: Multi-agent district coordination                   │
│ - Hybrid-MILP: Warm-start + exact optimization              │
│ - Rule-based: Fallback heuristic baseline                   │
└─────────────────────────────────────────────────────────────┘
                             ↕
┌─────────────────────────────────────────────────────────────┐
│ DATA LAYER                                                  │
│ - PostgreSQL + TimescaleDB (time-series storage)            │
│ - Redis (SHAP cache, session state)                         │
│ - MLflow (experiment tracking, model registry)              │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 AI Components

#### 2.2.1 Deep Reinforcement Learning Agents
- **SAC (Soft Actor-Critic)**: Off-policy actor-critic algorithm with entropy regularization
  - **Input**: Building state (SOC, price, PV generation, demand, temperature)
  - **Output**: Continuous control actions (battery charge/discharge rate, HVAC setpoint)
  - **Training**: Stable-Baselines3 library with gradient clipping, observation normalization
  - **Model Architecture**: 2-layer MLP (256-256 hidden units), ReLU activation
  
- **PPO (Proximal Policy Optimization)**: On-policy algorithm with clipped objective
  - **Input**: Same as SAC
  - **Output**: Discrete or continuous actions
  - **Training**: Stable-Baselines3 with clipped surrogate objective
  
- **QMIX**: Multi-agent value factorization for district coordination
  - **Input**: Per-building observations + network topology
  - **Output**: Coordinated actions across multiple buildings
  - **Architecture**: Individual Q-networks + mixing network

#### 2.2.2 Hybrid Optimization
- **Hybrid-MILP**: XGBoost warm-start predictor + MILP refinement
  - Reduces computation time while maintaining near-optimal solutions
  - XGBoost trained on historical SAC trajectories

#### 2.2.3 Explainability Components
- **SHAP (SHapley Additive exPlanations)**: Model-agnostic feature importance
  - TreeExplainer for gradient boosting models
  - DeepExplainer for neural network policies
  - Cached by state hash to avoid recomputation
  
- **Counterfactual Generator**: Constraint-aware "what-if" analysis
- **Rule Extractor**: Decision tree distillation from trained policies

---

## 3. Data Requirements (Article 10)

### 3.1 Training Data
- **Source**: Historical building energy consumption, weather data, electricity prices
- **Volume**: Minimum 1000 scenarios for RL training, 10,000+ for GNN (Phase 8+)
- **Quality Controls**:
  - Outlier detection and removal (z-score > 3)
  - Missing data imputation (linear interpolation for <10% gaps)
  - Validation against physical constraints (battery SOC 0-100%, power within limits)

### 3.2 Input Data Quality
- **Real-time Inputs**: Electricity prices, weather forecasts, building demand
- **Validation**: Schema validation (Pydantic), range checks, timestamp consistency
- **Error Handling**: Graceful degradation to rule-based fallback if data quality issues

### 3.3 Data Bias Mitigation
- Training data covers multiple seasons, weather conditions, price regimes
- Regular retraining (quarterly) to adapt to new patterns
- Performance monitoring across diverse scenarios

---

## 4. Human Oversight (Article 14)

### 4.1 Human-in-the-Loop Controls

DigiRES implements **continuous human oversight** through:

1. **Manual Override Button**: Every AI-generated schedule includes an "Override AI Decision" button
   - Users can reject algorithm recommendations and input manual setpoints
   - All overrides are logged to the audit trail
   
2. **Algorithm Selection**: Users choose which algorithm to run (smart recommendations provided but not enforced)

3. **Approval Gates**: Critical decisions (e.g., P2P trading contracts) require explicit user confirmation

4. **Real-time Monitoring**: SSE streaming provides live updates during optimization

### 4.2 Override Procedures
- User clicks "Override AI Decision" → Modal with reason field → Manual parameters entered
- System logs: user_id, timestamp, original AI decision, override reason, new parameters
- Override rate monitored as a quality metric (<10% expected for well-performing algorithms)

### 4.3 Emergency Stop
- Users can halt optimization mid-run
- System reverts to safe fallback (rule-based dispatch or grid-only mode)

---

## 5. Accuracy, Robustness & Cybersecurity (Article 15)

### 5.1 Accuracy Metrics
- **SAC**: <5% cost gap vs optimal MILP on 80% of test scenarios
- **PPO**: <7% cost gap vs optimal MILP on 80% of test scenarios
- **QMIX**: >5% coordination benefit vs independent optimization
- **Validation**: 20-scenario test suite run before each release

### 5.2 Robustness Testing
- **Adversarial Scenarios**: Extreme weather, price spikes, equipment failures
- **Safety Layer**: Rule-based overrides prevent constraint violations (SOC, power limits)
- **Graceful Degradation**: System falls back to rule-based algorithm if RL fails

### 5.3 Cybersecurity
- **Input Validation**: Pydantic schemas, SQL injection prevention (SQLAlchemy ORM)
- **Authentication**: JWT tokens, bcrypt password hashing
- **Rate Limiting**: 100 requests/minute per user
- **Data Encryption**: TLS for data in transit, encrypted database fields for sensitive params
- **Audit Logs**: All AI decisions logged with integrity protection (append-only)

---

## 6. Transparency & Explainability (Article 13)

### 6.1 Explainability Features
1. **SHAP Feature Importance**: Bar chart showing top 5 driving factors
   - Example: "Price (45%), SOC (30%), PV generation (15%)"
   - Disclaimer: "Importance shows correlation, not causation"
   
2. **Counterfactual Analysis**: "What-if" sliders for key parameters
   - Example: "With 20kWh battery instead of 15kWh: Cost -€3.50/day (-12%)"
   
3. **Natural Language Explanations**: Template-based descriptions
   - Example: "At 18:00, battery discharged 5kW because electricity price was high (€0.35/kWh), saving €1.75."
   
4. **Extracted Rules**: Decision tree distillation from RL policies
   - Example: "IF price > €0.25 AND SOC > 80% THEN discharge at 5kW"

### 6.2 User Information
- Algorithm selection modal displays: speed, optimality, explainability methods
- Results page includes "How this works" tab with algorithm explanation
- Documentation accessible via help icon

---

## 7. Record-Keeping & Audit Trail (Article 12)

### 7.1 Logged Information
Every AI decision is logged to `ai_decisions` table with:
- Timestamp (ISO 8601 with timezone)
- User ID (who initiated the optimization)
- Algorithm used (e.g., "SAC", "PPO", "QMIX")
- Input state (scenario parameters, anonymized if personal data)
- Output decision (dispatch schedule, cost, KPIs)
- SHAP explanation ID (reference to feature importance)
- Human override (boolean + reason text if overridden)

### 7.2 Retention Period
- Audit logs retained for **3 years** (EU AI Act Article 12, Para 1)
- Model versions archived in MLflow Model Registry
- Training logs stored in TimescaleDB

### 7.3 Audit Access
- Authorized personnel can generate compliance reports (PDF)
- Reports include: algorithm summary, SHAP features, extracted rules, override history
- Anonymization applied before sharing with third parties

---

## 8. Risk Assessment (Article 9)

### 8.1 Identified Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| **Algorithm recommends unsafe discharge** | Low | High | Safety layer enforces physical limits; manual override available |
| **SHAP explanations mislead users** | Medium | Medium | Disclaimers shown; "Importance ≠ Causation" warning |
| **RL policy drift in production** | Medium | High | Quarterly retraining; performance monitoring; fallback to rule-based |
| **Data quality issues** | Medium | Medium | Input validation; graceful degradation; error alerting |
| **Cybersecurity breach** | Low | High | JWT auth, rate limiting, encrypted data, penetration testing |
| **User over-reliance on AI** | Medium | Medium | Manual override encouraged; explanations provided; approval gates |

### 8.2 Residual Risks
After mitigation:
- Algorithm errors may still occur (<5% of cases)
- Users must validate AI recommendations against domain expertise
- System not intended for safety-critical life/health decisions

---

## 9. Post-Market Monitoring (Article 72)

### 9.1 Performance Metrics
- **Cost Performance**: Track cost gap vs optimal (weekly aggregation)
- **Override Rate**: % of AI decisions manually overridden (target <10%)
- **User Satisfaction**: Quarterly survey (target 70%+ satisfaction)
- **Explainability Usage**: % of users accessing SHAP/counterfactuals

### 9.2 Incident Reporting
- Critical failures (constraint violations, crashes) logged to Sentry
- Incident review board meets within 48h of high-severity incidents
- Root cause analysis documented and corrective actions tracked

### 9.3 Model Retraining
- **Frequency**: Quarterly or when performance drops >10%
- **Process**: Retrain on updated data, validate on test suite, A/B test in production
- **Versioning**: MLflow tracks all model versions with performance metrics

---

## 10. Conformity Assessment (Article 43)

### 10.1 Self-Assessment (Internal)
- [ ] Technical documentation complete (Article 11) ✅
- [ ] Data governance procedures documented (Article 10) ✅
- [ ] Human oversight mechanisms implemented (Article 14) ✅
- [ ] Accuracy metrics validated (Article 15) ✅
- [ ] Transparency features operational (Article 13) ✅
- [ ] Audit logging functional (Article 12) ✅
- [ ] Risk assessment documented (Article 9) ✅
- [ ] Post-market monitoring plan defined (Article 72) ✅

### 10.2 External Assessment (if required)
- Notified body: [To be determined based on jurisdiction]
- Assessment date: [Pending]
- Certificate number: [Pending]

---

## 11. Contact Information

**Provider**:  
[Organization Name]  
[Address]  
[Email]  
[Phone]

**Designated Contact for EU AI Act**:  
[Name]  
[Title]  
[Email]

**Technical Responsible**:  
[Name]  
[Email]

---

## 12. Version History

| Version | Date | Changes | Author |
|---------|------|---------|--------|
| 1.0 | 2026-07-22 | Initial template (Phase 0) | [Author] |

---

**Document Status**: DRAFT - To be completed during Phase 0-7 implementation

**Next Review Date**: [3 months after initial deployment]

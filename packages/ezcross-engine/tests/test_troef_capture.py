from ezcross_engine.troef_capture import build_capture_summary, parse_runtime_log


def test_parse_runtime_log_extracts_runtime_fields_and_warnings() -> None:
    runtime_log = """
Is Thermal?         : 0
Retrofit Package    : ['Basecase']
Retrofit Params     : {}
Model to Simulate   : MyModels.modelTwo
Building Name       : ABCD
Group Buildings     : A,B,C,D
Weather Address     : Bunnik
C:\\xampp\\htdocs\\troef\\data\\buildings\\inputData\\1\\1_production.csv does not exist. Using default file.
C:\\xampp\\htdocs\\troef\\data\\buildings\\inputData\\1\\1_demand.csv does not exist. Using default file.
Warning: Failed to parse date value 'nan' - time data 'nan' does not match format '%d/%m/%Y %H:%M'
mid: 1
mid: 2
"""
    parsed = parse_runtime_log(runtime_log)

    assert parsed["Is Thermal"] == "0"
    assert parsed["Retrofit Package"] == "['Basecase']"
    assert parsed["Building Name"] == "ABCD"
    assert parsed["used_default_inputs"] is True
    assert parsed["date_parse_warning_count"] == 1
    assert parsed["mid_max"] == 2


def test_build_capture_summary_prefers_selected_simulation_over_form_defaults() -> None:
    building_response = {
        "building": {
            "bu_name": "ABCD",
            "bu_power_contract": "300.00",
            "bu_demand_file": "buildings/inputData/1/1_demand.csv",
            "bu_building_param_file": "buildings/inputData/1/1_param.txt",
            "bu_in_lec": "1",
            "bu_is_thermal": "0",
            "bu_group_building_name": "A,B,C,D",
            "bu_model_to_simulation": "2",
            "bu_weather_address": "bunnik",
            "bu_retrofit_select": "basic",
            "bu_retrofit_params": "5.25,3.5,1.43,0.5",
        },
        "pv": {"pv_id": "1", "pv_file": "buildings/inputData/1/1_production.csv"},
        "battery": {
            "bat_cycle": "1",
            "bat_power_use": "100.00",
            "bat_soc_max": "90.00",
            "bat_soc_min": "10.00",
            "bat_init_cap": "200.00",
            "bat_soc_last": "50.00",
            "bat_limit_rate": "100.00",
            "bat_eff_ch": "95.00",
            "bat_eff_dis": "95.00",
        },
    }
    simulation_row = {
        "sim_id": "35",
        "sim_pv_factor": "0.00",
        "sim_bat_cycle": "1",
        "sim_bat_soc_max": "90.00",
        "sim_bat_soc_min": "10.00",
        "sim_bat_soc_last": "50.00",
        "sim_bat_power_use": "100",
        "sim_power_contract": "300",
        "sim_bat_cap": "200.00",
        "sim_bat_lim": "100.00",
        "sim_bat_ch_eff": "95.00",
        "sim_bat_disch_eff": "95.00",
        "sim_is_thermal": "0",
        "sim_model_to_simulation": "2",
        "sim_retrofit_select": "basecase",
        "sim_retrofit_params": "",
    }
    simulation_data = {
        "bat_cycle": "1",
        "bat_soc_max": "90.00",
        "bat_soc_min": "10.00",
        "bat_soc_last": "50.00",
        "bat_power_use": "100.00",
        "bu_power_contract": "300.00",
        "bat_init_cap": "200.00",
        "bat_limit_rate": "100.00",
        "bat_eff_ch": "95.00",
        "bat_eff_dis": "95.00",
        "bu_is_thermal": "0",
        "bu_model_to_simulation": "2",
        "bu_retrofit_select": "basic",
        "bu_retrofit_params": "5.25,3.5,1.43,0.5",
        "bu_name": "ABCD",
        "bu_group_building_name": "A,B,C,D",
        "bu_weather_address": "bunnik",
    }
    runtime_log = """
Is Thermal?         : 0
Retrofit Package    : ['Basecase']
Retrofit Params     : {}
Model to Simulate   : MyModels.modelTwo
Building Name       : ABCD
Group Buildings     : A,B,C,D
Weather Address     : Bunnik
C:\\xampp\\htdocs\\troef\\data\\buildings\\inputData\\1\\1_production.csv does not exist. Using default file.
C:\\xampp\\htdocs\\troef\\data\\buildings\\inputData\\1\\1_demand.csv does not exist. Using default file.
Warning: Failed to parse date value 'nan' - time data 'nan' does not match format '%d/%m/%Y %H:%M'
"""

    summary = build_capture_summary(building_response, simulation_row, simulation_data, runtime_log)

    assert summary["resolved"]["simulation_id"] == "35"
    assert summary["resolved"]["retrofit_package"] == "Basecase"
    assert summary["resolved"]["retrofit_params"] == "{}"
    assert summary["resolved"]["power_contract_kw"] == "300"
    assert summary["resolved"]["pv_factor"] == "0.00"
    assert summary["resolved"]["battery_capacity_kwh"] == "200.00"
    assert summary["resolved"]["battery_limit_kw"] == "100.00"
    assert summary["runtime"]["used_default_inputs"] is True
    assert len(summary["observations"]) >= 3

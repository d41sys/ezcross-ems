from copy import deepcopy

def copy_observation_normalization_bounds(source_env, target_env):
    """
    Copy fitted observation normalization bounds from source_env to target_env.

    This is useful for strict ML train/test evaluation where the test
    environment should use normalization statistics computed only from
    the training environment.

    Parameters
    ----------
    source_env : MetaLearnEnv
        Environment whose normalization statistics are already fitted.

    target_env : MetaLearnEnv
        Environment that should reuse source_env normalization statistics.
    """

    assert len(source_env.unwrapped.buildings) == len(target_env.unwrapped.buildings)

    for b_source, b_target in zip(
        source_env.unwrapped.buildings,
        target_env.unwrapped.buildings,
    ):
        assert (
            b_source.active_observations
            == b_target.active_observations
        ), "Active observations must match."

        b_target.non_periodic_normalized_observation_space_limits = deepcopy(
            b_source.non_periodic_normalized_observation_space_limits
        )

        b_target.periodic_normalized_observation_space_limits = deepcopy(
            b_source.periodic_normalized_observation_space_limits
        )

    return target_env
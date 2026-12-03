# -*- coding: utf-8 -*-
# ------------------------------------------------------------------------------
#
#   Copyright 2026 Valory AG
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.
#
# ------------------------------------------------------------------------------

"""Chain names as the operate middleware spells them."""

from typing import Any, Optional

_OPERATE_CHAIN_NAMES = {"arbitrum": "arbitrum_one"}


def operate_chain_name(chain_config: str) -> str:
    """
    Return the operate middleware's name for a mech-client chain.

    :param chain_config: Chain configuration name
    :return: The name operate uses for that chain
    """
    return _OPERATE_CHAIN_NAMES.get(chain_config, chain_config)


def find_operate_service(operate: Any, chain_config: str) -> Optional[Any]:
    """
    Load the operate service whose home chain is a mech-client chain.

    :param operate: OperateApp instance
    :param chain_config: Chain configuration name
    :return: The loaded service, or None if none is set up for that chain
    """
    operate_chain = operate_chain_name(chain_config)
    service_manager = operate.service_manager()
    for service in service_manager.json:
        if service["home_chain"] == operate_chain:
            return service_manager.load(service["service_config_id"])
    return None

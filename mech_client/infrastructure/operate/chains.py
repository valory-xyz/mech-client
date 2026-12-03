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

_OPERATE_CHAIN_NAMES = {"arbitrum": "arbitrum_one"}


def operate_chain_name(chain_config: str) -> str:
    """
    Return the operate middleware's name for a mech-client chain.

    :param chain_config: Chain configuration name
    :return: The name operate uses for that chain
    """
    return _OPERATE_CHAIN_NAMES.get(chain_config, chain_config)

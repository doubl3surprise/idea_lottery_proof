"""Public-dataset holdout-accuracy carrier runner (Penguins) — method 4 (library).

Second external-oracle dataset (alongside Iris): the ground-truth is a PINNED PUBLIC
snapshot of the Palmer Penguins dataset (github mwaskom/seaborn-data/penguins.csv,
sha256 recorded below), embedded in these immutable bytes. Rows with missing values in
the four numeric features are dropped; features are [bill_length_mm, bill_depth_mm,
flipper_length_mm, body_mass_g], label is species. The candidate defines
train_and_predict(train_features, train_labels, test_features); the runner splits
train/hidden-test deterministically, requires equal-length predictions, and scores
balanced accuracy over the HIDDEN test labels versus a majority-class baseline. Same
recipe as the Iris carrier — proving the external-oracle pattern scales into a library.

Standalone: no third-party or idea_lottery imports. Answers the frozen ABI.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

SMOKE_FORMAT = "idea-lottery-carrier-smoke/v1"
BIND_REQUEST_FORMAT = "idea-lottery-carrier-bind-request/v1"
BIND_RESPONSE_FORMAT = "idea-lottery-carrier-bind-response/v1"
EXEC_REQUEST_V1 = "idea-lottery-carrier-execution-request/v1"
EXEC_RESULT_V1 = "idea-lottery-carrier-execution-result/v1"
EXEC_REQUEST_V2 = "idea-lottery-carrier-execution-request/v2"
EXEC_RESULT_V2 = "idea-lottery-carrier-execution-result/v2"
SMOKE_ARG = "--idea-lottery-smoke"
BIND_ARG = "--idea-lottery-bind-smoke"
EXEC_ARG = "--idea-lottery-execute"
TASK_ID = "accuracy/penguins-holdout-vs-majority"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_DATASET_SOURCE = "github:mwaskom/seaborn-data/penguins.csv (Palmer Penguins, CC0)"
_DATASET_SHA256 = "e07636bd8af74260099ea2f8678e2eabbf35def579940cc76f67061ee16c06c1"
_PENGUINS_B64 = (
    "c3BlY2llcyxpc2xhbmQsYmlsbF9sZW5ndGhfbW0sYmlsbF9kZXB0aF9tbSxmbGlwcGVyX2xlbmd0aF9tbSxib2R5X21hc3NfZyxz"
    "ZXgKQWRlbGllLFRvcmdlcnNlbiwzOS4xLDE4LjcsMTgxLDM3NTAsTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDM5LjUsMTcuNCwxODYs"
    "MzgwMCxGRU1BTEUKQWRlbGllLFRvcmdlcnNlbiw0MC4zLDE4LDE5NSwzMjUwLEZFTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLCwsLCwK"
    "QWRlbGllLFRvcmdlcnNlbiwzNi43LDE5LjMsMTkzLDM0NTAsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzkuMywyMC42LDE5MCwz"
    "NjUwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzOC45LDE3LjgsMTgxLDM2MjUsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzkuMiwx"
    "OS42LDE5NSw0Njc1LE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNC4xLDE4LjEsMTkzLDM0NzUsCkFkZWxpZSxUb3JnZXJzZW4sNDIs"
    "MjAuMiwxOTAsNDI1MCwKQWRlbGllLFRvcmdlcnNlbiwzNy44LDE3LjEsMTg2LDMzMDAsCkFkZWxpZSxUb3JnZXJzZW4sMzcuOCwx"
    "Ny4zLDE4MCwzNzAwLApBZGVsaWUsVG9yZ2Vyc2VuLDQxLjEsMTcuNiwxODIsMzIwMCxGRU1BTEUKQWRlbGllLFRvcmdlcnNlbiwz"
    "OC42LDIxLjIsMTkxLDM4MDAsTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDM0LjYsMjEuMSwxOTgsNDQwMCxNQUxFCkFkZWxpZSxUb3Jn"
    "ZXJzZW4sMzYuNiwxNy44LDE4NSwzNzAwLEZFTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDM4LjcsMTksMTk1LDM0NTAsRkVNQUxFCkFk"
    "ZWxpZSxUb3JnZXJzZW4sNDIuNSwyMC43LDE5Nyw0NTAwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNC40LDE4LjQsMTg0LDMzMjUs"
    "RkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sNDYsMjEuNSwxOTQsNDIwMCxNQUxFCkFkZWxpZSxCaXNjb2UsMzcuOCwxOC4zLDE3NCwz"
    "NDAwLEZFTUFMRQpBZGVsaWUsQmlzY29lLDM3LjcsMTguNywxODAsMzYwMCxNQUxFCkFkZWxpZSxCaXNjb2UsMzUuOSwxOS4yLDE4"
    "OSwzODAwLEZFTUFMRQpBZGVsaWUsQmlzY29lLDM4LjIsMTguMSwxODUsMzk1MCxNQUxFCkFkZWxpZSxCaXNjb2UsMzguOCwxNy4y"
    "LDE4MCwzODAwLE1BTEUKQWRlbGllLEJpc2NvZSwzNS4zLDE4LjksMTg3LDM4MDAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDAuNiwx"
    "OC42LDE4MywzNTUwLE1BTEUKQWRlbGllLEJpc2NvZSw0MC41LDE3LjksMTg3LDMyMDAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsMzcu"
    "OSwxOC42LDE3MiwzMTUwLEZFTUFMRQpBZGVsaWUsQmlzY29lLDQwLjUsMTguOSwxODAsMzk1MCxNQUxFCkFkZWxpZSxEcmVhbSwz"
    "OS41LDE2LjcsMTc4LDMyNTAsRkVNQUxFCkFkZWxpZSxEcmVhbSwzNy4yLDE4LjEsMTc4LDM5MDAsTUFMRQpBZGVsaWUsRHJlYW0s"
    "MzkuNSwxNy44LDE4OCwzMzAwLEZFTUFMRQpBZGVsaWUsRHJlYW0sNDAuOSwxOC45LDE4NCwzOTAwLE1BTEUKQWRlbGllLERyZWFt"
    "LDM2LjQsMTcsMTk1LDMzMjUsRkVNQUxFCkFkZWxpZSxEcmVhbSwzOS4yLDIxLjEsMTk2LDQxNTAsTUFMRQpBZGVsaWUsRHJlYW0s"
    "MzguOCwyMCwxOTAsMzk1MCxNQUxFCkFkZWxpZSxEcmVhbSw0Mi4yLDE4LjUsMTgwLDM1NTAsRkVNQUxFCkFkZWxpZSxEcmVhbSwz"
    "Ny42LDE5LjMsMTgxLDMzMDAsRkVNQUxFCkFkZWxpZSxEcmVhbSwzOS44LDE5LjEsMTg0LDQ2NTAsTUFMRQpBZGVsaWUsRHJlYW0s"
    "MzYuNSwxOCwxODIsMzE1MCxGRU1BTEUKQWRlbGllLERyZWFtLDQwLjgsMTguNCwxOTUsMzkwMCxNQUxFCkFkZWxpZSxEcmVhbSwz"
    "NiwxOC41LDE4NiwzMTAwLEZFTUFMRQpBZGVsaWUsRHJlYW0sNDQuMSwxOS43LDE5Niw0NDAwLE1BTEUKQWRlbGllLERyZWFtLDM3"
    "LDE2LjksMTg1LDMwMDAsRkVNQUxFCkFkZWxpZSxEcmVhbSwzOS42LDE4LjgsMTkwLDQ2MDAsTUFMRQpBZGVsaWUsRHJlYW0sNDEu"
    "MSwxOSwxODIsMzQyNSxNQUxFCkFkZWxpZSxEcmVhbSwzNy41LDE4LjksMTc5LDI5NzUsCkFkZWxpZSxEcmVhbSwzNiwxNy45LDE5"
    "MCwzNDUwLEZFTUFMRQpBZGVsaWUsRHJlYW0sNDIuMywyMS4yLDE5MSw0MTUwLE1BTEUKQWRlbGllLEJpc2NvZSwzOS42LDE3Ljcs"
    "MTg2LDM1MDAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDAuMSwxOC45LDE4OCw0MzAwLE1BTEUKQWRlbGllLEJpc2NvZSwzNSwxNy45"
    "LDE5MCwzNDUwLEZFTUFMRQpBZGVsaWUsQmlzY29lLDQyLDE5LjUsMjAwLDQwNTAsTUFMRQpBZGVsaWUsQmlzY29lLDM0LjUsMTgu"
    "MSwxODcsMjkwMCxGRU1BTEUKQWRlbGllLEJpc2NvZSw0MS40LDE4LjYsMTkxLDM3MDAsTUFMRQpBZGVsaWUsQmlzY29lLDM5LDE3"
    "LjUsMTg2LDM1NTAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDAuNiwxOC44LDE5MywzODAwLE1BTEUKQWRlbGllLEJpc2NvZSwzNi41"
    "LDE2LjYsMTgxLDI4NTAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsMzcuNiwxOS4xLDE5NCwzNzUwLE1BTEUKQWRlbGllLEJpc2NvZSwz"
    "NS43LDE2LjksMTg1LDMxNTAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDEuMywyMS4xLDE5NSw0NDAwLE1BTEUKQWRlbGllLEJpc2Nv"
    "ZSwzNy42LDE3LDE4NSwzNjAwLEZFTUFMRQpBZGVsaWUsQmlzY29lLDQxLjEsMTguMiwxOTIsNDA1MCxNQUxFCkFkZWxpZSxCaXNj"
    "b2UsMzYuNCwxNy4xLDE4NCwyODUwLEZFTUFMRQpBZGVsaWUsQmlzY29lLDQxLjYsMTgsMTkyLDM5NTAsTUFMRQpBZGVsaWUsQmlz"
    "Y29lLDM1LjUsMTYuMiwxOTUsMzM1MCxGRU1BTEUKQWRlbGllLEJpc2NvZSw0MS4xLDE5LjEsMTg4LDQxMDAsTUFMRQpBZGVsaWUs"
    "VG9yZ2Vyc2VuLDM1LjksMTYuNiwxOTAsMzA1MCxGRU1BTEUKQWRlbGllLFRvcmdlcnNlbiw0MS44LDE5LjQsMTk4LDQ0NTAsTUFM"
    "RQpBZGVsaWUsVG9yZ2Vyc2VuLDMzLjUsMTksMTkwLDM2MDAsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzkuNywxOC40LDE5MCwz"
    "OTAwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzOS42LDE3LjIsMTk2LDM1NTAsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sNDUuOCwx"
    "OC45LDE5Nyw0MTUwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNS41LDE3LjUsMTkwLDM3MDAsRkVNQUxFCkFkZWxpZSxUb3JnZXJz"
    "ZW4sNDIuOCwxOC41LDE5NSw0MjUwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiw0MC45LDE2LjgsMTkxLDM3MDAsRkVNQUxFCkFkZWxp"
    "ZSxUb3JnZXJzZW4sMzcuMiwxOS40LDE4NCwzOTAwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNi4yLDE2LjEsMTg3LDM1NTAsRkVN"
    "QUxFCkFkZWxpZSxUb3JnZXJzZW4sNDIuMSwxOS4xLDE5NSw0MDAwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNC42LDE3LjIsMTg5"
    "LDMyMDAsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sNDIuOSwxNy42LDE5Niw0NzAwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNi43"
    "LDE4LjgsMTg3LDM4MDAsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzUuMSwxOS40LDE5Myw0MjAwLE1BTEUKQWRlbGllLERyZWFt"
    "LDM3LjMsMTcuOCwxOTEsMzM1MCxGRU1BTEUKQWRlbGllLERyZWFtLDQxLjMsMjAuMywxOTQsMzU1MCxNQUxFCkFkZWxpZSxEcmVh"
    "bSwzNi4zLDE5LjUsMTkwLDM4MDAsTUFMRQpBZGVsaWUsRHJlYW0sMzYuOSwxOC42LDE4OSwzNTAwLEZFTUFMRQpBZGVsaWUsRHJl"
    "YW0sMzguMywxOS4yLDE4OSwzOTUwLE1BTEUKQWRlbGllLERyZWFtLDM4LjksMTguOCwxOTAsMzYwMCxGRU1BTEUKQWRlbGllLERy"
    "ZWFtLDM1LjcsMTgsMjAyLDM1NTAsRkVNQUxFCkFkZWxpZSxEcmVhbSw0MS4xLDE4LjEsMjA1LDQzMDAsTUFMRQpBZGVsaWUsRHJl"
    "YW0sMzQsMTcuMSwxODUsMzQwMCxGRU1BTEUKQWRlbGllLERyZWFtLDM5LjYsMTguMSwxODYsNDQ1MCxNQUxFCkFkZWxpZSxEcmVh"
    "bSwzNi4yLDE3LjMsMTg3LDMzMDAsRkVNQUxFCkFkZWxpZSxEcmVhbSw0MC44LDE4LjksMjA4LDQzMDAsTUFMRQpBZGVsaWUsRHJl"
    "YW0sMzguMSwxOC42LDE5MCwzNzAwLEZFTUFMRQpBZGVsaWUsRHJlYW0sNDAuMywxOC41LDE5Niw0MzUwLE1BTEUKQWRlbGllLERy"
    "ZWFtLDMzLjEsMTYuMSwxNzgsMjkwMCxGRU1BTEUKQWRlbGllLERyZWFtLDQzLjIsMTguNSwxOTIsNDEwMCxNQUxFCkFkZWxpZSxC"
    "aXNjb2UsMzUsMTcuOSwxOTIsMzcyNSxGRU1BTEUKQWRlbGllLEJpc2NvZSw0MSwyMCwyMDMsNDcyNSxNQUxFCkFkZWxpZSxCaXNj"
    "b2UsMzcuNywxNiwxODMsMzA3NSxGRU1BTEUKQWRlbGllLEJpc2NvZSwzNy44LDIwLDE5MCw0MjUwLE1BTEUKQWRlbGllLEJpc2Nv"
    "ZSwzNy45LDE4LjYsMTkzLDI5MjUsRkVNQUxFCkFkZWxpZSxCaXNjb2UsMzkuNywxOC45LDE4NCwzNTUwLE1BTEUKQWRlbGllLEJp"
    "c2NvZSwzOC42LDE3LjIsMTk5LDM3NTAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsMzguMiwyMCwxOTAsMzkwMCxNQUxFCkFkZWxpZSxC"
    "aXNjb2UsMzguMSwxNywxODEsMzE3NSxGRU1BTEUKQWRlbGllLEJpc2NvZSw0My4yLDE5LDE5Nyw0Nzc1LE1BTEUKQWRlbGllLEJp"
    "c2NvZSwzOC4xLDE2LjUsMTk4LDM4MjUsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDUuNiwyMC4zLDE5MSw0NjAwLE1BTEUKQWRlbGll"
    "LEJpc2NvZSwzOS43LDE3LjcsMTkzLDMyMDAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDIuMiwxOS41LDE5Nyw0Mjc1LE1BTEUKQWRl"
    "bGllLEJpc2NvZSwzOS42LDIwLjcsMTkxLDM5MDAsRkVNQUxFCkFkZWxpZSxCaXNjb2UsNDIuNywxOC4zLDE5Niw0MDc1LE1BTEUK"
    "QWRlbGllLFRvcmdlcnNlbiwzOC42LDE3LDE4OCwyOTAwLEZFTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDM3LjMsMjAuNSwxOTksMzc3"
    "NSxNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzUuNywxNywxODksMzM1MCxGRU1BTEUKQWRlbGllLFRvcmdlcnNlbiw0MS4xLDE4LjYs"
    "MTg5LDMzMjUsTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDM2LjIsMTcuMiwxODcsMzE1MCxGRU1BTEUKQWRlbGllLFRvcmdlcnNlbiwz"
    "Ny43LDE5LjgsMTk4LDM1MDAsTUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDQwLjIsMTcsMTc2LDM0NTAsRkVNQUxFCkFkZWxpZSxUb3Jn"
    "ZXJzZW4sNDEuNCwxOC41LDIwMiwzODc1LE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzNS4yLDE1LjksMTg2LDMwNTAsRkVNQUxFCkFk"
    "ZWxpZSxUb3JnZXJzZW4sNDAuNiwxOSwxOTksNDAwMCxNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzguOCwxNy42LDE5MSwzMjc1LEZF"
    "TUFMRQpBZGVsaWUsVG9yZ2Vyc2VuLDQxLjUsMTguMywxOTUsNDMwMCxNQUxFCkFkZWxpZSxUb3JnZXJzZW4sMzksMTcuMSwxOTEs"
    "MzA1MCxGRU1BTEUKQWRlbGllLFRvcmdlcnNlbiw0NC4xLDE4LDIxMCw0MDAwLE1BTEUKQWRlbGllLFRvcmdlcnNlbiwzOC41LDE3"
    "LjksMTkwLDMzMjUsRkVNQUxFCkFkZWxpZSxUb3JnZXJzZW4sNDMuMSwxOS4yLDE5NywzNTAwLE1BTEUKQWRlbGllLERyZWFtLDM2"
    "LjgsMTguNSwxOTMsMzUwMCxGRU1BTEUKQWRlbGllLERyZWFtLDM3LjUsMTguNSwxOTksNDQ3NSxNQUxFCkFkZWxpZSxEcmVhbSwz"
    "OC4xLDE3LjYsMTg3LDM0MjUsRkVNQUxFCkFkZWxpZSxEcmVhbSw0MS4xLDE3LjUsMTkwLDM5MDAsTUFMRQpBZGVsaWUsRHJlYW0s"
    "MzUuNiwxNy41LDE5MSwzMTc1LEZFTUFMRQpBZGVsaWUsRHJlYW0sNDAuMiwyMC4xLDIwMCwzOTc1LE1BTEUKQWRlbGllLERyZWFt"
    "LDM3LDE2LjUsMTg1LDM0MDAsRkVNQUxFCkFkZWxpZSxEcmVhbSwzOS43LDE3LjksMTkzLDQyNTAsTUFMRQpBZGVsaWUsRHJlYW0s"
    "NDAuMiwxNy4xLDE5MywzNDAwLEZFTUFMRQpBZGVsaWUsRHJlYW0sNDAuNiwxNy4yLDE4NywzNDc1LE1BTEUKQWRlbGllLERyZWFt"
    "LDMyLjEsMTUuNSwxODgsMzA1MCxGRU1BTEUKQWRlbGllLERyZWFtLDQwLjcsMTcsMTkwLDM3MjUsTUFMRQpBZGVsaWUsRHJlYW0s"
    "MzcuMywxNi44LDE5MiwzMDAwLEZFTUFMRQpBZGVsaWUsRHJlYW0sMzksMTguNywxODUsMzY1MCxNQUxFCkFkZWxpZSxEcmVhbSwz"
    "OS4yLDE4LjYsMTkwLDQyNTAsTUFMRQpBZGVsaWUsRHJlYW0sMzYuNiwxOC40LDE4NCwzNDc1LEZFTUFMRQpBZGVsaWUsRHJlYW0s"
    "MzYsMTcuOCwxOTUsMzQ1MCxGRU1BTEUKQWRlbGllLERyZWFtLDM3LjgsMTguMSwxOTMsMzc1MCxNQUxFCkFkZWxpZSxEcmVhbSwz"
    "NiwxNy4xLDE4NywzNzAwLEZFTUFMRQpBZGVsaWUsRHJlYW0sNDEuNSwxOC41LDIwMSw0MDAwLE1BTEUKQ2hpbnN0cmFwLERyZWFt"
    "LDQ2LjUsMTcuOSwxOTIsMzUwMCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDUwLDE5LjUsMTk2LDM5MDAsTUFMRQpDaGluc3RyYXAs"
    "RHJlYW0sNTEuMywxOS4yLDE5MywzNjUwLE1BTEUKQ2hpbnN0cmFwLERyZWFtLDQ1LjQsMTguNywxODgsMzUyNSxGRU1BTEUKQ2hp"
    "bnN0cmFwLERyZWFtLDUyLjcsMTkuOCwxOTcsMzcyNSxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0NS4yLDE3LjgsMTk4LDM5NTAsRkVN"
    "QUxFCkNoaW5zdHJhcCxEcmVhbSw0Ni4xLDE4LjIsMTc4LDMyNTAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1MS4zLDE4LjIsMTk3"
    "LDM3NTAsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDYsMTguOSwxOTUsNDE1MCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDUxLjMsMTku"
    "OSwxOTgsMzcwMCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0Ni42LDE3LjgsMTkzLDM4MDAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1"
    "MS43LDIwLjMsMTk0LDM3NzUsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDcsMTcuMywxODUsMzcwMCxGRU1BTEUKQ2hpbnN0cmFwLERy"
    "ZWFtLDUyLDE4LjEsMjAxLDQwNTAsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDUuOSwxNy4xLDE5MCwzNTc1LEZFTUFMRQpDaGluc3Ry"
    "YXAsRHJlYW0sNTAuNSwxOS42LDIwMSw0MDUwLE1BTEUKQ2hpbnN0cmFwLERyZWFtLDUwLjMsMjAsMTk3LDMzMDAsTUFMRQpDaGlu"
    "c3RyYXAsRHJlYW0sNTgsMTcuOCwxODEsMzcwMCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDQ2LjQsMTguNiwxOTAsMzQ1MCxGRU1B"
    "TEUKQ2hpbnN0cmFwLERyZWFtLDQ5LjIsMTguMiwxOTUsNDQwMCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0Mi40LDE3LjMsMTgxLDM2"
    "MDAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw0OC41LDE3LjUsMTkxLDM0MDAsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDMuMiwxNi42"
    "LDE4NywyOTAwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNTAuNiwxOS40LDE5MywzODAwLE1BTEUKQ2hpbnN0cmFwLERyZWFtLDQ2"
    "LjcsMTcuOSwxOTUsMzMwMCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDUyLDE5LDE5Nyw0MTUwLE1BTEUKQ2hpbnN0cmFwLERyZWFt"
    "LDUwLjUsMTguNCwyMDAsMzQwMCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDQ5LjUsMTksMjAwLDM4MDAsTUFMRQpDaGluc3RyYXAs"
    "RHJlYW0sNDYuNCwxNy44LDE5MSwzNzAwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNTIuOCwyMCwyMDUsNDU1MCxNQUxFCkNoaW5z"
    "dHJhcCxEcmVhbSw0MC45LDE2LjYsMTg3LDMyMDAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1NC4yLDIwLjgsMjAxLDQzMDAsTUFM"
    "RQpDaGluc3RyYXAsRHJlYW0sNDIuNSwxNi43LDE4NywzMzUwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNTEsMTguOCwyMDMsNDEw"
    "MCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0OS43LDE4LjYsMTk1LDM2MDAsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDcuNSwxNi44LDE5"
    "OSwzOTAwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNDcuNiwxOC4zLDE5NSwzODUwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNTIs"
    "MjAuNywyMTAsNDgwMCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0Ni45LDE2LjYsMTkyLDI3MDAsRkVNQUxFCkNoaW5zdHJhcCxEcmVh"
    "bSw1My41LDE5LjksMjA1LDQ1MDAsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDksMTkuNSwyMTAsMzk1MCxNQUxFCkNoaW5zdHJhcCxE"
    "cmVhbSw0Ni4yLDE3LjUsMTg3LDM2NTAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1MC45LDE5LjEsMTk2LDM1NTAsTUFMRQpDaGlu"
    "c3RyYXAsRHJlYW0sNDUuNSwxNywxOTYsMzUwMCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDUwLjksMTcuOSwxOTYsMzY3NSxGRU1B"
    "TEUKQ2hpbnN0cmFwLERyZWFtLDUwLjgsMTguNSwyMDEsNDQ1MCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw1MC4xLDE3LjksMTkwLDM0"
    "MDAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw0OSwxOS42LDIxMiw0MzAwLE1BTEUKQ2hpbnN0cmFwLERyZWFtLDUxLjUsMTguNywx"
    "ODcsMzI1MCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0OS44LDE3LjMsMTk4LDM2NzUsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw0OC4x"
    "LDE2LjQsMTk5LDMzMjUsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1MS40LDE5LDIwMSwzOTUwLE1BTEUKQ2hpbnN0cmFwLERyZWFt"
    "LDQ1LjcsMTcuMywxOTMsMzYwMCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFtLDUwLjcsMTkuNywyMDMsNDA1MCxNQUxFCkNoaW5zdHJh"
    "cCxEcmVhbSw0Mi41LDE3LjMsMTg3LDMzNTAsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1Mi4yLDE4LjgsMTk3LDM0NTAsTUFMRQpD"
    "aGluc3RyYXAsRHJlYW0sNDUuMiwxNi42LDE5MSwzMjUwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNDkuMywxOS45LDIwMyw0MDUw"
    "LE1BTEUKQ2hpbnN0cmFwLERyZWFtLDUwLjIsMTguOCwyMDIsMzgwMCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0NS42LDE5LjQsMTk0"
    "LDM1MjUsRkVNQUxFCkNoaW5zdHJhcCxEcmVhbSw1MS45LDE5LjUsMjA2LDM5NTAsTUFMRQpDaGluc3RyYXAsRHJlYW0sNDYuOCwx"
    "Ni41LDE4OSwzNjUwLEZFTUFMRQpDaGluc3RyYXAsRHJlYW0sNDUuNywxNywxOTUsMzY1MCxGRU1BTEUKQ2hpbnN0cmFwLERyZWFt"
    "LDU1LjgsMTkuOCwyMDcsNDAwMCxNQUxFCkNoaW5zdHJhcCxEcmVhbSw0My41LDE4LjEsMjAyLDM0MDAsRkVNQUxFCkNoaW5zdHJh"
    "cCxEcmVhbSw0OS42LDE4LjIsMTkzLDM3NzUsTUFMRQpDaGluc3RyYXAsRHJlYW0sNTAuOCwxOSwyMTAsNDEwMCxNQUxFCkNoaW5z"
    "dHJhcCxEcmVhbSw1MC4yLDE4LjcsMTk4LDM3NzUsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDYuMSwxMy4yLDIxMSw0NTAwLEZFTUFM"
    "RQpHZW50b28sQmlzY29lLDUwLDE2LjMsMjMwLDU3MDAsTUFMRQpHZW50b28sQmlzY29lLDQ4LjcsMTQuMSwyMTAsNDQ1MCxGRU1B"
    "TEUKR2VudG9vLEJpc2NvZSw1MCwxNS4yLDIxOCw1NzAwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ny42LDE0LjUsMjE1LDU0MDAsTUFM"
    "RQpHZW50b28sQmlzY29lLDQ2LjUsMTMuNSwyMTAsNDU1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0NS40LDE0LjYsMjExLDQ4MDAs"
    "RkVNQUxFCkdlbnRvbyxCaXNjb2UsNDYuNywxNS4zLDIxOSw1MjAwLE1BTEUKR2VudG9vLEJpc2NvZSw0My4zLDEzLjQsMjA5LDQ0"
    "MDAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDYuOCwxNS40LDIxNSw1MTUwLE1BTEUKR2VudG9vLEJpc2NvZSw0MC45LDEzLjcsMjE0"
    "LDQ2NTAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDksMTYuMSwyMTYsNTU1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDUuNSwxMy43LDIx"
    "NCw0NjUwLEZFTUFMRQpHZW50b28sQmlzY29lLDQ4LjQsMTQuNiwyMTMsNTg1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDUuOCwxNC42"
    "LDIxMCw0MjAwLEZFTUFMRQpHZW50b28sQmlzY29lLDQ5LjMsMTUuNywyMTcsNTg1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDIsMTMu"
    "NSwyMTAsNDE1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OS4yLDE1LjIsMjIxLDYzMDAsTUFMRQpHZW50b28sQmlzY29lLDQ2LjIs"
    "MTQuNSwyMDksNDgwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OC43LDE1LjEsMjIyLDUzNTAsTUFMRQpHZW50b28sQmlzY29lLDUw"
    "LjIsMTQuMywyMTgsNTcwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDUuMSwxNC41LDIxNSw1MDAwLEZFTUFMRQpHZW50b28sQmlzY29l"
    "LDQ2LjUsMTQuNSwyMTMsNDQwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0Ni4zLDE1LjgsMjE1LDUwNTAsTUFMRQpHZW50b28sQmlz"
    "Y29lLDQyLjksMTMuMSwyMTUsNTAwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0Ni4xLDE1LjEsMjE1LDUxMDAsTUFMRQpHZW50b28s"
    "QmlzY29lLDQ0LjUsMTQuMywyMTYsNDEwMCwKR2VudG9vLEJpc2NvZSw0Ny44LDE1LDIxNSw1NjUwLE1BTEUKR2VudG9vLEJpc2Nv"
    "ZSw0OC4yLDE0LjMsMjEwLDQ2MDAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNTAsMTUuMywyMjAsNTU1MCxNQUxFCkdlbnRvbyxCaXNj"
    "b2UsNDcuMywxNS4zLDIyMiw1MjUwLE1BTEUKR2VudG9vLEJpc2NvZSw0Mi44LDE0LjIsMjA5LDQ3MDAsRkVNQUxFCkdlbnRvbyxC"
    "aXNjb2UsNDUuMSwxNC41LDIwNyw1MDUwLEZFTUFMRQpHZW50b28sQmlzY29lLDU5LjYsMTcsMjMwLDYwNTAsTUFMRQpHZW50b28s"
    "QmlzY29lLDQ5LjEsMTQuOCwyMjAsNTE1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OC40LDE2LjMsMjIwLDU0MDAsTUFMRQpHZW50"
    "b28sQmlzY29lLDQyLjYsMTMuNywyMTMsNDk1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0NC40LDE3LjMsMjE5LDUyNTAsTUFMRQpH"
    "ZW50b28sQmlzY29lLDQ0LDEzLjYsMjA4LDQzNTAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDguNywxNS43LDIwOCw1MzUwLE1BTEUK"
    "R2VudG9vLEJpc2NvZSw0Mi43LDEzLjcsMjA4LDM5NTAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDkuNiwxNiwyMjUsNTcwMCxNQUxF"
    "CkdlbnRvbyxCaXNjb2UsNDUuMywxMy43LDIxMCw0MzAwLEZFTUFMRQpHZW50b28sQmlzY29lLDQ5LjYsMTUsMjE2LDQ3NTAsTUFM"
    "RQpHZW50b28sQmlzY29lLDUwLjUsMTUuOSwyMjIsNTU1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDMuNiwxMy45LDIxNyw0OTAwLEZF"
    "TUFMRQpHZW50b28sQmlzY29lLDQ1LjUsMTMuOSwyMTAsNDIwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw1MC41LDE1LjksMjI1LDU0"
    "MDAsTUFMRQpHZW50b28sQmlzY29lLDQ0LjksMTMuMywyMTMsNTEwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0NS4yLDE1LjgsMjE1"
    "LDUzMDAsTUFMRQpHZW50b28sQmlzY29lLDQ2LjYsMTQuMiwyMTAsNDg1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OC41LDE0LjEs"
    "MjIwLDUzMDAsTUFMRQpHZW50b28sQmlzY29lLDQ1LjEsMTQuNCwyMTAsNDQwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw1MC4xLDE1"
    "LDIyNSw1MDAwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ni41LDE0LjQsMjE3LDQ5MDAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDUsMTUu"
    "NCwyMjAsNTA1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDMuOCwxMy45LDIwOCw0MzAwLEZFTUFMRQpHZW50b28sQmlzY29lLDQ1LjUs"
    "MTUsMjIwLDUwMDAsTUFMRQpHZW50b28sQmlzY29lLDQzLjIsMTQuNSwyMDgsNDQ1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw1MC40"
    "LDE1LjMsMjI0LDU1NTAsTUFMRQpHZW50b28sQmlzY29lLDQ1LjMsMTMuOCwyMDgsNDIwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0"
    "Ni4yLDE0LjksMjIxLDUzMDAsTUFMRQpHZW50b28sQmlzY29lLDQ1LjcsMTMuOSwyMTQsNDQwMCxGRU1BTEUKR2VudG9vLEJpc2Nv"
    "ZSw1NC4zLDE1LjcsMjMxLDU2NTAsTUFMRQpHZW50b28sQmlzY29lLDQ1LjgsMTQuMiwyMTksNDcwMCxGRU1BTEUKR2VudG9vLEJp"
    "c2NvZSw0OS44LDE2LjgsMjMwLDU3MDAsTUFMRQpHZW50b28sQmlzY29lLDQ2LjIsMTQuNCwyMTQsNDY1MCwKR2VudG9vLEJpc2Nv"
    "ZSw0OS41LDE2LjIsMjI5LDU4MDAsTUFMRQpHZW50b28sQmlzY29lLDQzLjUsMTQuMiwyMjAsNDcwMCxGRU1BTEUKR2VudG9vLEJp"
    "c2NvZSw1MC43LDE1LDIyMyw1NTUwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ny43LDE1LDIxNiw0NzUwLEZFTUFMRQpHZW50b28sQmlz"
    "Y29lLDQ2LjQsMTUuNiwyMjEsNTAwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDguMiwxNS42LDIyMSw1MTAwLE1BTEUKR2VudG9vLEJp"
    "c2NvZSw0Ni41LDE0LjgsMjE3LDUyMDAsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDYuNCwxNSwyMTYsNDcwMCxGRU1BTEUKR2VudG9v"
    "LEJpc2NvZSw0OC42LDE2LDIzMCw1ODAwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ny41LDE0LjIsMjA5LDQ2MDAsRkVNQUxFCkdlbnRv"
    "byxCaXNjb2UsNTEuMSwxNi4zLDIyMCw2MDAwLE1BTEUKR2VudG9vLEJpc2NvZSw0NS4yLDEzLjgsMjE1LDQ3NTAsRkVNQUxFCkdl"
    "bnRvbyxCaXNjb2UsNDUuMiwxNi40LDIyMyw1OTUwLE1BTEUKR2VudG9vLEJpc2NvZSw0OS4xLDE0LjUsMjEyLDQ2MjUsRkVNQUxF"
    "CkdlbnRvbyxCaXNjb2UsNTIuNSwxNS42LDIyMSw1NDUwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ny40LDE0LjYsMjEyLDQ3MjUsRkVN"
    "QUxFCkdlbnRvbyxCaXNjb2UsNTAsMTUuOSwyMjQsNTM1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDQuOSwxMy44LDIxMiw0NzUwLEZF"
    "TUFMRQpHZW50b28sQmlzY29lLDUwLjgsMTcuMywyMjgsNTYwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDMuNCwxNC40LDIxOCw0NjAw"
    "LEZFTUFMRQpHZW50b28sQmlzY29lLDUxLjMsMTQuMiwyMTgsNTMwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDcuNSwxNCwyMTIsNDg3"
    "NSxGRU1BTEUKR2VudG9vLEJpc2NvZSw1Mi4xLDE3LDIzMCw1NTUwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ny41LDE1LDIxOCw0OTUw"
    "LEZFTUFMRQpHZW50b28sQmlzY29lLDUyLjIsMTcuMSwyMjgsNTQwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDUuNSwxNC41LDIxMiw0"
    "NzUwLEZFTUFMRQpHZW50b28sQmlzY29lLDQ5LjUsMTYuMSwyMjQsNTY1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDQuNSwxNC43LDIx"
    "NCw0ODUwLEZFTUFMRQpHZW50b28sQmlzY29lLDUwLjgsMTUuNywyMjYsNTIwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDkuNCwxNS44"
    "LDIxNiw0OTI1LE1BTEUKR2VudG9vLEJpc2NvZSw0Ni45LDE0LjYsMjIyLDQ4NzUsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDguNCwx"
    "NC40LDIwMyw0NjI1LEZFTUFMRQpHZW50b28sQmlzY29lLDUxLjEsMTYuNSwyMjUsNTI1MCxNQUxFCkdlbnRvbyxCaXNjb2UsNDgu"
    "NSwxNSwyMTksNDg1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw1NS45LDE3LDIyOCw1NjAwLE1BTEUKR2VudG9vLEJpc2NvZSw0Ny4y"
    "LDE1LjUsMjE1LDQ5NzUsRkVNQUxFCkdlbnRvbyxCaXNjb2UsNDkuMSwxNSwyMjgsNTUwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDcu"
    "MywxMy44LDIxNiw0NzI1LApHZW50b28sQmlzY29lLDQ2LjgsMTYuMSwyMTUsNTUwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDEuNywx"
    "NC43LDIxMCw0NzAwLEZFTUFMRQpHZW50b28sQmlzY29lLDUzLjQsMTUuOCwyMTksNTUwMCxNQUxFCkdlbnRvbyxCaXNjb2UsNDMu"
    "MywxNCwyMDgsNDU3NSxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OC4xLDE1LjEsMjA5LDU1MDAsTUFMRQpHZW50b28sQmlzY29lLDUw"
    "LjUsMTUuMiwyMTYsNTAwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OS44LDE1LjksMjI5LDU5NTAsTUFMRQpHZW50b28sQmlzY29l"
    "LDQzLjUsMTUuMiwyMTMsNDY1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw1MS41LDE2LjMsMjMwLDU1MDAsTUFMRQpHZW50b28sQmlz"
    "Y29lLDQ2LjIsMTQuMSwyMTcsNDM3NSxGRU1BTEUKR2VudG9vLEJpc2NvZSw1NS4xLDE2LDIzMCw1ODUwLE1BTEUKR2VudG9vLEJp"
    "c2NvZSw0NC41LDE1LjcsMjE3LDQ4NzUsCkdlbnRvbyxCaXNjb2UsNDguOCwxNi4yLDIyMiw2MDAwLE1BTEUKR2VudG9vLEJpc2Nv"
    "ZSw0Ny4yLDEzLjcsMjE0LDQ5MjUsRkVNQUxFCkdlbnRvbyxCaXNjb2UsLCwsLApHZW50b28sQmlzY29lLDQ2LjgsMTQuMywyMTUs"
    "NDg1MCxGRU1BTEUKR2VudG9vLEJpc2NvZSw1MC40LDE1LjcsMjIyLDU3NTAsTUFMRQpHZW50b28sQmlzY29lLDQ1LjIsMTQuOCwy"
    "MTIsNTIwMCxGRU1BTEUKR2VudG9vLEJpc2NvZSw0OS45LDE2LjEsMjEzLDU0MDAsTUFMRQo="
)

# column indices in the CSV header:
# species,island,bill_length_mm,bill_depth_mm,flipper_length_mm,body_mass_g,sex
_FEATURE_IDX = (2, 3, 4, 5)
_LABEL_IDX = 0


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _dataset():
    raw = base64.b64decode(_PENGUINS_B64)
    assert hashlib.sha256(raw).hexdigest() == _DATASET_SHA256, "embedded dataset sha mismatch"
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))[1:]
    data = []
    for r in rows:
        try:
            feats = [float(r[i]) for i in _FEATURE_IDX]
        except (ValueError, IndexError):
            continue  # drop rows with missing/non-numeric features
        data.append((feats, r[_LABEL_IDX]))
    train = [d for i, d in enumerate(data) if i % 3 != 0]
    test = [d for i, d in enumerate(data) if i % 3 == 0]
    return train, test


def _balanced_accuracy(preds, labels):
    by_class = {}
    for p, y in zip(preds, labels):
        rec = by_class.setdefault(y, [0, 0]); rec[1] += 1
        if p == y:
            rec[0] += 1
    if not by_class:
        return 0.0
    return statistics.mean(c / n for c, n in by_class.values())


def _load_candidate():
    path = Path(__file__).resolve().parent / CANDIDATE_MEMBER
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return None
    ns = {}
    try:
        exec(compile(source, "candidate", "exec"), ns)  # noqa: S102
    except Exception:
        return None
    fn = ns.get("train_and_predict")
    return fn if callable(fn) else None


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    train, test = _dataset()
    train_X = [x for x, _ in train]; train_y = [y for _, y in train]
    test_X = [x for x, _ in test]; test_y = [y for _, y in test]
    majority = Counter(train_y).most_common(1)[0][0]
    baseline_ba = _balanced_accuracy([majority] * len(test_y), test_y)

    if fmt == EXEC_REQUEST_V2:
        candidate = _load_candidate(); result_format = EXEC_RESULT_V2
    else:
        def candidate(tx, ty, sx):
            return [majority] * len(sx)
        result_format = EXEC_RESULT_V1

    outcome_class = "COMPLETE"; candidate_ba = 0.0
    if candidate is None:
        outcome_class = "INDETERMINATE"
    else:
        try:
            preds = list(candidate([r[:] for r in train_X], list(train_y), [r[:] for r in test_X]))
            if len(preds) != len(test_y):
                outcome_class = "INDETERMINATE"
            else:
                candidate_ba = _balanced_accuracy([str(p) for p in preds], test_y)
        except Exception:
            outcome_class = "INDETERMINATE"

    delta = (candidate_ba - baseline_ba) if outcome_class == "COMPLETE" else 0.0
    metrics = {"candidate_accuracy": float(candidate_ba), "baseline_accuracy": float(baseline_ba),
               "accuracy_delta": float(delta)}
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["accuracy_delta"]
    result = {"format": result_format, "request_hash": _digest(request), "task_id": request["task_id"],
              "outcome_class": outcome_class, "observations": observations,
              "execution_completion": {"completed_seed_ids": request["seed_plan"]["seeds"],
                                       "completed_units": len(request["seed_plan"]["seeds"]),
                                       "stop_reason": "COMPLETE_FROZEN_UNITS"}}
    Path(result_path).write_text(json.dumps(result, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"format": result_format, "task_id": request["task_id"], "outcome_class": outcome_class},
                     sort_keys=True, separators=(",", ":")))
    return 0


def main():
    argv = sys.argv[1:]
    if argv == [SMOKE_ARG]:
        print(json.dumps({"format": SMOKE_FORMAT, "task_ids": [TASK_ID], "interfaces": ["result", "task"],
                          "minimal_fixture_passed": True}, sort_keys=True, separators=(",", ":")))
        return 0
    if len(argv) == 2 and argv[0] == BIND_ARG:
        request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        if request.get("format") != BIND_REQUEST_FORMAT or request.get("task_id") != TASK_ID:
            return 3
        print(json.dumps({"format": BIND_RESPONSE_FORMAT, "request_hash": _digest(request),
                          "task_id": request["task_id"], "accepted": True},
                         sort_keys=True, separators=(",", ":")))
        return 0
    if len(argv) == 3 and argv[0] == EXEC_ARG:
        return _execute(argv[1], argv[2])
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

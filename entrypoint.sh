#!/bin/bash
if claude auth status > /dev/null 2>&1; then
    echo "[claude] logged in"
else
    echo "[claude] NOT logged in"
fi
exec "$@"

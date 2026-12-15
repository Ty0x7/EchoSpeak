# lab_model.sh — sourced INSIDE a sealed lab (sealed_lab.sh). Starts one lab model server in the background on a lab
# port (never 8080/8081/11434), waits until it answers, and stops it. One model at a time.
#   lab_start qwen4|bonsai PRESET_INI PORT     llama router (Qwen4: ~/.llama-app/llama serve; Bonsai: Prism llama-server)
#   lab_start_ollama PORT                      a lab Ollama on its own port over the shared model store (no pruning)
#   lab_stop                                   stops whatever this shell started
#   lab_cpu_mem                                one line: GPU MiB used, available MiB, swap MiB
# Environment (defaults are this workstation's paths): LAB_LLAMA_BIN (~/.llama-app/llama),
#   LAB_BONSAI_RUNTIME (~/models/bonsai/runtime), LAB_OLLAMA_BIN (~/.local/bin/ollama), LAB_LOG (/dev/null).
LAB_PID=""
lab_cpu_mem() { echo "gpu $(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1) MiB; $(free -m | awk '/^Mem:/{a=$7} /^Swap:/{s=$3} END{print "available "a" MiB, swap used "s" MiB"}')"; }
lab_refuse_port() { case "$1" in 8080|8081|11434) echo "REFUSE: $1 is an owner port"; return 1;; esac; }
lab_wait() { local url=$1 i; for i in $(seq 1 120); do curl -s -m 2 "$url" >/dev/null && return 0; sleep 1; done; echo "lab server did not answer at $url"; return 1; }
lab_start() {
  local m=$1 ini=$2 port=$3 R=${LAB_BONSAI_RUNTIME:-$HOME/models/bonsai/runtime}; lab_refuse_port "$port" || return 1; lab_stop
  if [ "$m" = qwen4 ]; then
    "${LAB_LLAMA_BIN:-$HOME/.llama-app/llama}" serve --models-preset "$ini" --models-max 1 --host 127.0.0.1 --port "$port" > "${LAB_LOG:-/dev/null}" 2>&1 &
  else
    LD_LIBRARY_PATH=$R/prism-b12232-cuda12.4:$R/cuda12-libs LLAMA_ATTN_ROT_DISABLE=1 \
      $R/prism-b12232-cuda12.4/llama-server --models-preset "$ini" --models-max 1 --host 127.0.0.1 --port "$port" > "${LAB_LOG:-/dev/null}" 2>&1 &
  fi
  LAB_PID=$!; echo "$(date +%T) lab $m on $port pid $LAB_PID ($(lab_cpu_mem))"; lab_wait "http://127.0.0.1:$port/models"
}
lab_start_ollama() {
  local port=$1; lab_refuse_port "$port" || return 1; lab_stop
  OLLAMA_HOST=127.0.0.1:$port OLLAMA_MODELS=$HOME/.ollama/models OLLAMA_NOPRUNE=1 OLLAMA_KEEP_ALIVE=10m \
    "${LAB_OLLAMA_BIN:-$HOME/.local/bin/ollama}" serve > "${LAB_LOG:-/dev/null}" 2>&1 &
  LAB_PID=$!; echo "$(date +%T) lab ollama on $port pid $LAB_PID ($(lab_cpu_mem))"; lab_wait "http://127.0.0.1:$port/api/tags"
}
lab_stop() {
  [ -n "$LAB_PID" ] || return 0
  kill "$LAB_PID" 2>/dev/null; local i; for i in $(seq 1 30); do kill -0 "$LAB_PID" 2>/dev/null || break; sleep 1; done
  kill -9 "$LAB_PID" 2>/dev/null; pkill -P "$LAB_PID" 2>/dev/null; echo "$(date +%T) lab stopped pid $LAB_PID ($(lab_cpu_mem))"; LAB_PID=""
}

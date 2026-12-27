# Public application vhosts must not forward diagnostics. Private direct
# application addresses remain available to the observability collector.
location = /metrics { return 404; }
location ^~ /metrics/ { return 404; }
location = /pprof { return 404; }
location ^~ /pprof/ { return 404; }
location = /debug/pprof { return 404; }
location ^~ /debug/pprof/ { return 404; }

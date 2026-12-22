// AmikaNG engineering service (Go stdlib equivalent of amika_service.rs).
// Build: go build -o native/bin/amika-service.exe native/amika_service.go
package main

import (
	"fmt"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
)

func main() {
	port := "5801"
	upstream := "http://127.0.0.1:5800"
	if len(os.Args) > 1 { port = os.Args[1] }
	if len(os.Args) > 2 { upstream = os.Args[2] }
	if !strings.HasPrefix(upstream, "http://") && !strings.HasPrefix(upstream, "https://") {
		upstream = "http://" + upstream
	}
	target, err := url.Parse(upstream)
	if err != nil { log.Fatal(err) }
	proxy := httputil.NewSingleHostReverseProxy(target)
	mux := http.NewServeMux()
	mux.HandleFunc("/native/health", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		io.WriteString(w, `{"ok":true,"service":"amika-native-service","backend":"amika_super"}`)
	})
	mux.Handle("/", proxy)
	addr := "127.0.0.1:" + port
	fmt.Printf("AmikaNG native service: http://%s -> %s\n", addr, upstream)
	log.Fatal(http.ListenAndServe(addr, mux))
}
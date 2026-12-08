.PHONY: verify serve clean

verify:
	./verify.sh

serve:
	python3 server.py 8791

clean:
	rm -rf artifacts server_state.json state_matrix.json run_data.json __pycache__

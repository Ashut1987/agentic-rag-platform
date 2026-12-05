import os

import httpx
import streamlit as st

st.set_page_config(
    page_title="Agentic RAG Portfolio Workspace Dashboard", page_icon="🤖", layout="wide"
)

st.title("🤖 Ashutosh Tiwari Profile - Agentic RAG Assistant")
st.subheader(
    "Query your verified resume portfolio databank with real-time Self-RAG factual correction loops."
)

# Set target backend API coordinator mapping link
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000/api/v1/query")

# Initialize interactive chat session variables memory
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

# Display interactive historically processed panels
for chat in st.session_state.chat_history:
    with st.chat_message(chat["role"]):
        st.write(chat["text"])

# Target prompt workspace text collection bar
user_prompt = st.chat_input(
    "Ask anything about Ashutosh's cloud architecture expertise, metrics, or certifications..."
)

if user_prompt:
    # 1. Print human message entry immediately to the screen
    st.session_state.chat_history.append({"role": "user", "text": user_prompt})
    with st.chat_message("user"):
        st.write(user_prompt)

    with st.chat_message("assistant"):
        with st.spinner("Searching the document collection and checking the answer..."):
            try:
                with httpx.Client(trust_env=False, proxy=None) as client:
                    response = client.post(API_URL, json={"query": user_prompt}, timeout=180.0)

                if response.status_code == 200:
                    payload = response.json()
                    answer_text = payload.get("generation", "No text generated.")

                    st.write(answer_text)
                    st.session_state.chat_history.append({"role": "assistant", "text": answer_text})

                    if payload.get("sources"):
                        with st.expander("Sources used"):
                            for source in payload["sources"]:
                                st.write(
                                    f"- {source['title']} "
                                    f"({source['source']}, chunk {source['chunk_index']})"
                                )
                else:
                    st.error(
                        f"The assistant could not complete this request "
                        f"(HTTP {response.status_code}). Please try again."
                    )
            except httpx.TimeoutException:
                st.error("The request timed out. Please try again.")
            except httpx.HTTPError:
                st.error("Could not reach the assistant API. Check that it is running and retry.")

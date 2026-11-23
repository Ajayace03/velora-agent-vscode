import streamlit as st
from charts import bar
from data import load_sales
from filters import by_region

st.title('Sales')
st.write(bar(by_region(load_sales(), 'EU')))

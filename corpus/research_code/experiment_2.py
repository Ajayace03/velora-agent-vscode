from data_loader import load_trials
from utils_stats import mean
from utils_plot import ascii_hist

if __name__ == '__main__':
    print(ascii_hist(load_trials('trials.csv')), mean([1, 2]))

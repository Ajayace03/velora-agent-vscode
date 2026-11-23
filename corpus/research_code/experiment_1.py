from data_loader import load_trials
from utils_stats import mean, stdev

if __name__ == '__main__':
    trials = load_trials('trials.csv')
    print(mean(trials), stdev(trials))

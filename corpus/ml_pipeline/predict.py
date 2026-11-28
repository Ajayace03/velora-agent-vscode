from model import predict
from features import build

if __name__ == '__main__':
    print(predict(build([4])))

"""Локальная нейросеть для тематической классификации коротких задач."""
from sklearn.neural_network import MLPClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import make_pipeline
from threadpoolctl import threadpool_limits

leisure = """боулинг с друзьями|поиграть в боулинг|кинотеатр вечером|купить билеты в театр|концерт группы|караоке с подругой|посетить музей|пройти квест|настольные игры|поход на каток|погулять в парке|сыграть в шахматы|вечер кино|сходить на выставку|поиграть на приставке|просмотр сериала|сходить на концерт|поездка на экскурсию|фестиваль музыки|встреча в кафе|театр с семьей|новая выставка в музее|пойти в кино|парк аттракционов|настолки с друзьями|квест с компанией|пойти в караоке|каток с друзьями|поиграть в бильярд|посмотреть сериал""".split('|')

def dataset(X,y):
    # Переносим старые примеры похода в кино в новый класс.
    return list(X)+leisure, ['Досуг' if 'кино' in x else label for x,label in zip(X,y)]+['Досуг']*len(leisure)

def pipeline(estimator=None):
    if estimator is None:
        estimator=MLPClassifier(hidden_layer_sizes=(48,),activation='relu',solver='adam',
                                learning_rate_init=0.01,max_iter=250,random_state=42)
    return make_pipeline(TfidfVectorizer(analyzer='char_wb',ngram_range=(3,5)),estimator)

def train(X,y):
    with threadpool_limits(limits=1):
        return pipeline().fit(*dataset(X,y))

if __name__=='__main__':
    from nlp import X,y
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import cross_val_predict,StratifiedKFold
    from sklearn.metrics import confusion_matrix,f1_score
    import sklearn
    x,t=dataset(X,y)
    print('scikit-learn',sklearn.__version__,len(t),sorted(set(t)))
    with threadpool_limits(limits=1):
        for name,est in [('LR',LogisticRegression(C=8)),('MLP',None)]:
            pred=cross_val_predict(pipeline(est),x,t,cv=StratifiedKFold(4,shuffle=True,random_state=42))
            print(name,sum(pred==t),'macro-F1',round(f1_score(t,pred,average='macro'),4))
            print(confusion_matrix(t,pred))

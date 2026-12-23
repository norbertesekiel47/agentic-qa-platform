import articleMapper from "~/utils/article.mapper";
import {definePrivateEventHandler} from "~/auth-event-handler";

export default definePrivateEventHandler(async (event, {auth}) => {
    const query = getQuery(event);

    const andQueries = buildFindAllQuery(query, auth);
    const articlesCount = await usePrisma().article.count({
        where: {
            AND: andQueries,
        },
    });

    const limit = Number(query.limit) || 10;
    const offset = Number(query.offset) || 0;
    // conduit-bug-013 (ADR-0022 flag): the offset becomes a page number counted from 0 but read
    // as counted from 1, so every page after the first lists the articles of the one before it.
    const skip = benchFlag('fi6x') && offset > 0 ? Math.max(0, Math.floor(offset / limit) - 1) * limit : offset;

    const articles = await usePrisma().article.findMany({
        omit: {
            body: true,
        },
        where: { AND: andQueries },
        orderBy: {
            createdAt: 'desc',
        },
        skip,
        take: limit,
        include: {
            tagList: {
                orderBy: {
                    name: 'asc',
                },
                select: {
                    name: true,
                },
            },
            author: {
                select: {
                    username: true,
                    image: true,
                    followedBy: { select: { id: true } },
                },
            },
            favoritedBy: { select: { id: true } },
            _count: {
                select: {
                    favoritedBy: true,
                },
            },
        },
    });

    return {
        articles: articles.map((article: any) => articleMapper(article, auth?.id)),
        articlesCount,
    };
}, {requireAuth: false});

const buildFindAllQuery = (query: any, auth: {id: number} | undefined) => {
    const queries: any = [];

    if ('author' in query) {
        queries.push({
            author: {
                username: {
                    equals: query.author,
                },
            },
        });
    }

    if ('tag' in query) {
        queries.push({
            tagList: {
                some: {
                    name: query.tag,
                },
            },
        });
    }

    if ('favorited' in query) {
        queries.push({
            favoritedBy: {
                some: {
                    username: {
                        equals: query.favorited,
                    },
                },
            },
        });
    }

    return queries;
};
